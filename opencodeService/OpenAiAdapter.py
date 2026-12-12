"""
功能：把 OpenCode 会话 API 适配为 OpenAI Chat Completions 与 Responses API。
实现：提供 /v1/models、/v1/chat/completions、/v1/responses；Responses 支持 JSON 与 SSE 文本流。
      仅接受本地/隧道请求；不把上游异常、凭据或完整内部响应泄露给调用方。
注册参数：host 默认 127.0.0.1；CLI 的 port 必须显式传入；upstream 由 CLI 或 ServiceCatalog 注入。
"""

import argparse
import json
import time
import uuid
from pathlib import Path
from http.server import BaseHTTPRequestHandler
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from kernel.transport.HttpJson import split_url
from kernel.registry.ServiceCatalog import ServiceCatalog

if __package__:
    from .OpenCodeClient import OpenCodeClient
else:
    # 直接执行 OpenAiAdapter.py 时，Python 把脚本目录放入 sys.path。
    from OpenCodeClient import OpenCodeClient


class OpenAiAdapter:
    """OpenAI 兼容 HTTP 适配器；一个实例拥有一个上游客户端与监听服务。"""

    def __init__(self, host="127.0.0.1", port=None, upstream=""):
        """host/port 为监听地址；port 必须由目录或调用方提供；upstream 为显式 OpenCode serve 地址。"""
        self.host = str(host)
        if port is None:
            raise ValueError("OpenCode 兼容端口必须由 ServiceCatalog 或调用方提供")
        self.port = int(port)
        self.client = OpenCodeClient(upstream)
        self.server = None

    @staticmethod
    def _chat_prompt(body):
        """body 为 Chat Completions 请求体；返回 roles 标注后的文本上下文。"""
        messages = body.get("messages") or []
        chunks = []
        for row in messages:
            if not isinstance(row, dict):
                continue
            content = OpenAiAdapter._message_text(row.get("content"))
            if content.strip():
                chunks.append(str(row.get("role") or "user") + ":\n" + content.strip())
        prompt = "\n\n".join(chunks)
        if not prompt.strip():
            raise ValueError("messages 不包含可处理的文本")
        return prompt

    @staticmethod
    def _message_text(value):
        """value 为 OpenAI message content 或 Responses input；返回合并文本。"""
        if isinstance(value, str):
            return value
        if not isinstance(value, list):
            return ""
        chunks = []
        for item in value:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            if kind in ("input_text", "output_text", "text"):
                text = item.get("text")
                if isinstance(text, str) and text:
                    chunks.append(text)
            elif kind == "refusal":
                text = item.get("refusal")
                if isinstance(text, str) and text:
                    chunks.append(text)
        return "\n".join(chunks)

    @classmethod
    def _responses_prompt(cls, body):
        """body 为 Responses 请求体；将 instructions 与 input 文本转成上游对话文本。"""
        chunks = []
        instructions = body.get("instructions")
        if isinstance(instructions, str) and instructions.strip():
            chunks.append("system:\n" + instructions.strip())
        value = body.get("input")
        if isinstance(value, str):
            if value.strip():
                chunks.append("user:\n" + value.strip())
        elif isinstance(value, list):
            for item in value:
                if not isinstance(item, dict):
                    continue
                item_type = item.get("type")
                role = item.get("role")
                if item_type == "message" or role:
                    role = str(role or "user")
                    content = cls._message_text(item.get("content"))
                    if content.strip():
                        chunks.append(role + ":\n" + content.strip())
                elif item_type == "function_call_output":
                    output = cls._message_text(item.get("output"))
                    if output.strip():
                        chunks.append("tool result:\n" + output.strip())
                elif item_type in ("input_text", "output_text"):
                    text = item.get("text")
                    if isinstance(text, str) and text.strip():
                        chunks.append(text.strip())
        prompt = "\n\n".join(chunks)
        if not prompt.strip():
            raise ValueError("Responses input 不包含可处理的文本")
        return prompt

    @staticmethod
    def _response_object(response_id, model, text, status="completed"):
        """response_id/model/text/status 为响应数据；返回 OpenAI Responses 对象。"""
        message_id = "msg_" + response_id.removeprefix("resp_")
        item = {
            "id": message_id,
            "type": "message",
            "status": status,
            "role": "assistant",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        }
        return {
            "id": response_id,
            "object": "response",
            "created_at": int(time.time()),
            "status": status,
            "model": model,
            "output": [item] if status == "completed" else [],
            "output_text": text if status == "completed" else "",
            "error": None,
            "incomplete_details": None,
            "usage": {
                "input_tokens": 0,
                "input_tokens_details": {"cached_tokens": 0},
                "output_tokens": 0,
                "output_tokens_details": {"reasoning_tokens": 0},
                "total_tokens": 0,
            },
        }

    @staticmethod
    def _sse_event(handler, event, payload):
        """handler/event/payload 为 SSE 写入目标、事件名与 JSON 数据。"""
        body = ("event: %s\ndata: %s\n\n" %
                (event, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))).encode("utf-8")
        handler.wfile.write(body)
        handler.wfile.flush()

    def _handler_class(self):
        """无参数；创建绑定当前适配器的 HTTP handler 类。"""
        adapter = self

        class Handler(BaseHTTPRequestHandler):
            """OpenAI 兼容路由；协议层只负责解析、调用应用与序列化。"""

            def log_message(self, fmt, *args):
                """无参数；禁止把提示词、响应正文或凭据写入访问日志。"""
                return

            def _reply(self, status, payload):
                """status/payload 为 JSON 响应；统一设置 content type 与长度。"""
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _body(self):
                """无参数；读取并解析请求体，限制最大 2 MiB。"""
                length = int(self.headers.get("Content-Length") or 0)
                if length < 0 or length > 2 * 1024 * 1024:
                    raise ValueError("请求体超过 2 MiB")
                value = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(value, dict):
                    raise ValueError("请求体必须是 JSON 对象")
                return value

            def do_GET(self):
                """处理 /v1/models；未登记路径返回 404。"""
                path = split_url(self.path).path.rstrip("/")
                if path in ("/v1/models", "/models"):
                    self._reply(200, {"object": "list", "data": [
                        {"id": "opencode", "object": "model", "created": 0, "owned_by": "synlove"}]})
                    return
                self._reply(404, {"error": {"message": "not found"}})

            def do_POST(self):
                """处理 Chat Completions 与 Responses；均转发到 OpenCode 会话。"""
                path = split_url(self.path).path.rstrip("/")
                try:
                    body = self._body()
                except Exception as error:  # noqa: BLE001
                    self._reply(400, {"error": {"message": str(error)[:160], "type": "invalid_request_error"}})
                    return
                model = str(body.get("model") or "opencode")
                try:
                    if path == "/v1/chat/completions":
                        prompt = adapter._chat_prompt(body)
                        text = adapter.client.chat(prompt)
                        self._reply(200, {
                            "id": "chatcmpl-" + uuid.uuid4().hex,
                            "object": "chat.completion",
                            "created": int(time.time()),
                            "model": model,
                            "choices": [{"index": 0, "finish_reason": "stop",
                                         "message": {"role": "assistant", "content": text}}],
                            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                        })
                        return

                    if path != "/v1/responses":
                        self._reply(404, {"error": {"message": "not found"}})
                        return

                    prompt = adapter._responses_prompt(body)
                    text = adapter.client.chat(prompt)
                    response_id = "resp_" + uuid.uuid4().hex
                    response = adapter._response_object(response_id, model, text)
                    if not body.get("stream", False):
                        self._reply(200, response)
                        return

                    # Codex wire_api=responses 使用 SSE；事件序列遵循 Responses 文本输出形状。
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.send_header("X-Accel-Buffering", "no")
                    self.end_headers()
                    self.close_connection = True
                    created = adapter._response_object(response_id, model, text, status="in_progress")
                    adapter._sse_event(self, "response.created", {"type": "response.created",
                                                                   "response": created})
                    adapter._sse_event(self, "response.in_progress", {"type": "response.in_progress",
                                                                      "response": created})
                    item = response["output"][0]
                    adapter._sse_event(self, "response.output_item.added", {
                        "type": "response.output_item.added", "response_id": response_id,
                        "output_index": 0, "item": {**item, "status": "in_progress", "content": []}})
                    adapter._sse_event(self, "response.content_part.added", {
                        "type": "response.content_part.added", "response_id": response_id,
                        "item_id": item["id"], "output_index": 0, "content_index": 0,
                        "part": {"type": "output_text", "text": "", "annotations": []}})
                    adapter._sse_event(self, "response.output_text.delta", {
                        "type": "response.output_text.delta", "response_id": response_id,
                        "item_id": item["id"], "output_index": 0, "content_index": 0,
                        "delta": text})
                    adapter._sse_event(self, "response.output_text.done", {
                        "type": "response.output_text.done", "response_id": response_id,
                        "item_id": item["id"], "output_index": 0, "content_index": 0, "text": text})
                    adapter._sse_event(self, "response.content_part.done", {
                        "type": "response.content_part.done", "response_id": response_id,
                        "item_id": item["id"], "output_index": 0, "content_index": 0,
                        "part": {"type": "output_text", "text": text, "annotations": []}})
                    adapter._sse_event(self, "response.output_item.done", {
                        "type": "response.output_item.done", "response_id": response_id,
                        "output_index": 0, "item": item})
                    adapter._sse_event(self, "response.completed", {
                        "type": "response.completed", "response": response})
                    return
                except (BrokenPipeError, ConnectionResetError):
                    return
                except ValueError as error:
                    self._reply(400, {"error": {"message": str(error)[:160],
                                                "type": "invalid_request_error"}})
                except Exception as error:  # noqa: BLE001
                    self._reply(502, {"error": {"message": str(error)[:200],
                                                "type": "upstream_error"}})

        return Handler

    def serve_forever(self):
        """无参数；启动 HTTP listener，直到进程被正常停止。"""
        self.server = BoundedHttpServer((self.host, self.port), self._handler_class())
        print("OpenAI adapter listening on %s:%s" % (self.host, self.port), flush=True)
        try:
            self.server.serve_forever()
        finally:
            self.server.server_close()
            self.server = None

    @staticmethod
    def run_cli():
        """无参数；解析启动参数并运行适配器。"""
        parser = argparse.ArgumentParser()
        parser.add_argument("--host", default="127.0.0.1")
        parser.add_argument("--port", type=int, required=True)
        parser.add_argument("--upstream", help="显式覆盖 OpenCode 上游地址")
        args = parser.parse_args()
        upstream = args.upstream
        if not upstream:
            root = Path(__file__).resolve().parents[1]
            upstream = ServiceCatalog(root=root).get_service("opencode").get("baseURL")
        if not upstream:
            raise ValueError("opencode.baseURL 未登记")
        OpenAiAdapter(args.host, args.port, upstream).serve_forever()


if __name__ == "__main__":
    OpenAiAdapter.run_cli()
