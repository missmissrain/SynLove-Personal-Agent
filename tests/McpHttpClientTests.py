"""功能：统一 MCP 通讯客户端迁移后的协议回归。
实现：假 HTTP 响应验证初始化、会话头、JSON/SSE 和显式失败，不连接设备。
注册参数：无。
"""
import json
import unittest
from unittest.mock import MagicMock
from urllib.error import HTTPError
from kernel.transport.McpHttpClient import McpHttpClient


class McpHttpClientTests(unittest.TestCase):
    """客户端迁入通讯层后保留设备端 MCP 协议。"""

    def response(self, data, headers=None):
        """data 为字节或 JSON 对象；headers 为响应头；构造上下文响应。"""
        response = MagicMock()
        response.headers = headers or {"Content-Type": "application/json"}
        response.read.return_value = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
        context = MagicMock()
        context.__enter__.return_value = response
        return context

    def client(self, responses):
        """responses 为有序假响应；返回不访问网络的 MCP 客户端。"""
        client = McpHttpClient("http://127.0.0.1:1/mcp", token="fake", timeout=3)
        client._opener = MagicMock()
        client._opener.open.side_effect = responses
        return client

    def test_handshake_session_and_tool_payload(self):
        """无参数；初始化一次、通知空响应、会话透传与工具参数保持一致。"""
        native = {"content": [{"type": "text", "text": "failed"}], "isError": True}
        client = self.client([
            self.response({"result": {}}, {"Content-Type": "application/json", "Mcp-Session-Id": "session"}),
            self.response(b""), self.response({"result": {"tools": [{"name": "screen"}]}}),
            self.response({"result": native})])
        self.assertEqual(client.tools(), [{"name": "screen"}])
        self.assertEqual(client.call_tool("screen", {"x": 1}), native)
        calls = client._opener.open.call_args_list
        messages = [json.loads(call.args[0].data) for call in calls]
        self.assertEqual([item["method"] for item in messages],
                         ["initialize", "notifications/initialized", "tools/list", "tools/call"])
        self.assertNotIn("id", messages[1])
        self.assertEqual(messages[-1]["params"], {"name": "screen", "arguments": {"x": 1}})
        self.assertEqual(calls[-1].args[0].get_header("Mcp-session-id"), "session")
        self.assertEqual(calls[-1].args[0].get_header("Authorization"), "Bearer fake")

    def test_sse_result_is_parsed(self):
        """无参数；SSE 心跳与进度不吞掉最终工具结果。"""
        client = self.client([self.response(
            b': ping\n\ndata: {"method":"notifications/progress"}\n\n'
            b'data: {"result":{"content":[{"type":"text","text":"ok"}]}}\n\n',
            {"Content-Type": "text/event-stream"})])
        client.initialized = True
        self.assertEqual(client.call_tool("screen")["content"][0]["text"], "ok")

    def test_initialization_failure_remains_retryable(self):
        """无参数；初始化错误不标记已连接，不发送后续工具请求。"""
        client = self.client([self.response({"error": {"message": "denied"}})])
        with self.assertRaisesRegex(RuntimeError, "denied"):
            client.tools()
        self.assertFalse(client.initialized)
        self.assertEqual(client._opener.open.call_count, 1)

    def test_protocol_and_transport_errors_are_explicit(self):
        """无参数；协议错误、非 JSON、无最终事件及连接失败均显式失败。"""
        for response in [
                self.response({"error": {"message": "offline"}}),
                self.response(b"not-json"),
                self.response(b": ping\n\n", {"Content-Type": "text/event-stream"})]:
            client = self.client([response])
            client.initialized = True
            with self.assertRaises(RuntimeError):
                client.tools()
        client = self.client([])
        client._opener.open.side_effect = OSError("fake")
        with self.assertRaisesRegex(RuntimeError, "连接失败"):
            client.tools()

    def test_missing_session_reinitializes_without_replaying_the_tool(self):
        """无参数；旧会话响应 404 后只在新请求时重新握手，原工具调用只发一次。"""
        error = HTTPError("http://127.0.0.1:1/mcp", 404, "Session not found", None, None)
        client = self.client([
            error,
            self.response({"result": {}}, {"Mcp-Session-Id": "new"}),
            self.response(b""),
            self.response({"result": {"tools": [{"name": "App"}]}}),
        ])
        client.session = "old"
        client.initialized = True
        with self.assertRaisesRegex(RuntimeError, "MCP HTTP 404"):
            client.call_tool("App", {"mode": "switch", "name": "fixture"})
        self.assertEqual(client.tools(), [{"name": "App"}])
        requests = [call.args[0] for call in client._opener.open.call_args_list]
        self.assertEqual([json.loads(req.data)["method"] for req in requests],
                         ["tools/call", "initialize", "notifications/initialized", "tools/list"])
        self.assertEqual([req.get_header("Mcp-session-id") for req in requests],
                         ["old", None, "new", "new"])

    def test_missing_tool_does_not_connect(self):
        """无参数；工具名为空时不进行网络请求。"""
        client = self.client([])
        with self.assertRaises(ValueError):
            client.call_tool("")
        client._opener.open.assert_not_called()
