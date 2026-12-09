"""功能：OpenCode OpenAI 兼容适配器的协议测试（Chat Completions 与 Responses）。

注册参数：无；使用内存桩作为 OpenCode 上游，不访问网络服务。
"""

import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

from opencodeService.OpenAiAdapter import OpenAiAdapter
from opencodeService.OpenCodeClient import OpenCodeClient


class OpenAiAdapterTests(unittest.TestCase):
    """验证 Codex 所需 Responses JSON/SSE 以及兼容 Chat Completions。"""

    def setUp(self):
        """无参数；启动绑定随机回环端口的测试 HTTP 服务。"""
        class FakeClient:
            """固定返回文本的上游桩。"""

            def chat(self, prompt):
                """prompt 为转换后的文本；返回固定助手正文。"""
                if not prompt.strip():
                    raise ValueError("empty prompt")
                return "fixture-answer"

        self.adapter = OpenAiAdapter(port=0)
        self.adapter.client = FakeClient()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.adapter._handler_class())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def tearDown(self):
        """无参数；关闭测试 HTTP listener 并等待线程退出。"""
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _post(self, path, payload, accept=None):
        """path/payload 为请求路径与 JSON；返回 (状态码, headers, body)。"""
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if accept:
            headers["Accept"] = accept
        request = urllib.request.Request(self.base + path, data=body, headers=headers)
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5) as response:
            return response.status, response.headers, response.read().decode("utf-8", "replace")

    def test_responses_json(self):
        """非流 Responses 请求返回标准 response/output/output_text 结构。"""
        status, headers, body = self._post("/v1/responses", {
            "model": "opencode",
            "input": [{"type": "message", "role": "user",
                       "content": [{"type": "input_text", "text": "hello"}]}],
        })
        data = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(data["object"], "response")
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["output_text"], "fixture-answer")
        self.assertEqual(data["output"][0]["content"][0]["type"], "output_text")

    def test_responses_sse(self):
        """stream=true 返回 Responses SSE 事件序列并以 response.completed 收尾。"""
        status, headers, body = self._post("/v1/responses", {
            "model": "opencode", "input": "hello", "stream": True,
        }, accept="text/event-stream")
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", headers.get("Content-Type", ""))
        for event in ("response.created", "response.output_text.delta", "response.completed"):
            self.assertIn("event: " + event, body)
        self.assertIn("fixture-answer", body)

    def test_chat_completions_remains_compatible(self):
        """现有 Chat Completions 请求保持可用。"""
        status, _headers, body = self._post("/v1/chat/completions", {
            "model": "opencode",
            "messages": [{"role": "user", "content": "hello"}],
        })
        data = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(data["object"], "chat.completion")
        self.assertEqual(data["choices"][0]["message"]["content"], "fixture-answer")

    def test_invalid_responses_body_returns_400(self):
        """空 Responses 输入返回 400，不调用上游或伪造答案。"""
        try:
            self._post("/v1/responses", {"model": "opencode", "input": []})
        except urllib.error.HTTPError as error:
            self.assertEqual(error.code, 400)
            self.assertIn("Responses input", error.read().decode("utf-8", "replace"))
        else:
            self.fail("空 input 应返回 400")

    def test_model_listing(self):
        """模型目录端点返回 opencode 模型 ID。"""
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                self.base + "/v1/models", timeout=5) as response:
            data = json.loads(response.read().decode("utf-8"))
        self.assertEqual(data["data"][0]["id"], "opencode")

    def test_upstream_extracts_only_text_parts(self):
        """OpenCode 响应中的 reasoning/tool 部分不冒充最终正文。"""
        message = {"parts": [{"type": "reasoning", "text": "internal"},
                             {"type": "text", "text": "answer"}]}
        self.assertEqual(OpenCodeClient._extract_text(message), "answer")


if __name__ == "__main__":
    unittest.main()
