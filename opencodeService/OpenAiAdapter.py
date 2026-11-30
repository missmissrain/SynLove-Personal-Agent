"""功能：把 opencode serve 的会话 API 适配成 OpenAI 兼容的 /v1/chat/completions。

实现：每条请求新建一个 opencode 会话，同步发送消息，抽取文本片段后按 OpenAI 响应格式返回；
     只支持非流式；模型名统一映射为 opencode 默认模型，请求里的 model 字段仅作展示。
注册参数：--port 监听端口（默认 4097）；--upstream opencode 地址（默认 http://127.0.0.1:4096）。
"""

import argparse
import json
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class OpenCodeClient:
    """opencode 会话 API 的最小客户端。"""

    def __init__(self, base):
        """base 为 opencode 地址。"""
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _call(self, method, path, payload=None, timeout=180):
        """method/path/payload 为请求；返回解析后的 JSON。"""
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(self.base + path, data=data, method=method,
                                         headers={"Content-Type": "application/json"})
        with self.opener.open(request, timeout=timeout) as response:
            raw = response.read()
        return json.loads(raw) if raw else {}

    def chat(self, prompt):
        """prompt 为文本；返回助手文本。"""
        session = self._call("POST", "/session", {"title": "openai-adapter"})
        session_id = session.get("id")
        if not session_id:
            raise RuntimeError("opencode 未返回会话 ID")
        message = self._call("POST", "/session/%s/message" % session_id,
                             {"parts": [{"type": "text", "text": prompt}]}, timeout=300)
        return extract_text(message)


def extract_text(message):
    """message 为 opencode 响应；拼接所有 text 片段。"""
    parts = message.get("parts") if isinstance(message, dict) else None
    if not parts:
        return ""
    chunks = [str(part.get("text") or "") for part in parts if part.get("type") == "text"]
    return "".join(chunks).strip()


class Handler(BaseHTTPRequestHandler):
    """OpenAI 兼容的最小路由。"""

    upstream = None

    def log_message(self, fmt, *args):
        """无参数；压掉逐请求日志。"""
        return

    def _reply(self, status, payload):
        """status/payload 为响应；写回 JSON。"""
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        """GET /v1/models 返回模型清单。"""
        if self.path.rstrip("/") in ("/v1/models", "/models"):
            self._reply(200, {"object": "list", "data": [
                {"id": "opencode", "object": "model", "owned_by": "synlove"}]})
            return
        self._reply(404, {"error": {"message": "not found"}})

    def do_POST(self):
        """POST /v1/chat/completions 转发到 opencode。"""
        if self.path.rstrip("/") != "/v1/chat/completions":
            self._reply(404, {"error": {"message": "not found"}})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:  # noqa: BLE001
            self._reply(400, {"error": {"message": "invalid json"}})
            return
        prompt = "\n".join(str(row.get("content") or "") for row in body.get("messages", [])
                           if row.get("role") in ("user", "system"))
        if not prompt.strip():
            self._reply(400, {"error": {"message": "empty prompt"}})
            return
        try:
            text = self.upstream.chat(prompt)
        except Exception as error:  # noqa: BLE001
            self._reply(502, {"error": {"message": str(error)[:200]}})
            return
        self._reply(200, {
            "id": "chatcmpl-opencode", "object": "chat.completion", "created": int(time.time()),
            "model": str(body.get("model") or "opencode"),
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        })


def main():
    """无参数；启动适配器。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=4097)
    parser.add_argument("--upstream", default="http://127.0.0.1:4096")
    args = parser.parse_args()
    Handler.upstream = OpenCodeClient(args.upstream)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print("adapter listening", args.port, flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
