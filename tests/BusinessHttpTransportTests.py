"""验证业务直连与中继共用 HTTP 安全边界。使用假连接，无网络请求。"""

import io
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from unittest.mock import MagicMock, patch

from kernel.transport.HttpJson import JsonHttpClient
from kernel.transport.RelayBusinessClient import RelayBusinessClient
from kernel.transport.ServiceTransport import ServiceTransport


class BusinessHttpTransportTests(unittest.TestCase):
    """验证限长、状态脱敏和读写重试策略。"""

    def test_direct_transport_keeps_binary_and_sanitizes_http_status(self):
        """无参数；确认二进制不经 JSON 编码，HTTP 失败不回显正文。"""
        cfg = {"baseURL": "http://127.0.0.1:9000/v1", "timeoutSeconds": 60}
        with patch.object(JsonHttpClient, "_build_opener") as build:
            opener = build.return_value
            reply = opener.open.return_value.__enter__.return_value
            reply.read.return_value = b"\x00\xff"
            result = ServiceTransport(cfg).request("POST", "/files", b"\xfe", "application/octet-stream", 2)
            self.assertEqual(result, b"\x00\xff")
            req = opener.open.call_args.args[0]
            self.assertEqual((req.get_method(), req.data), ("POST", b"\xfe"))
            self.assertEqual(opener.open.call_args.kwargs["timeout"], 30)
            reply.read.assert_called_once_with(3)
            reply.read.return_value = b"123"
            with self.assertRaisesRegex(RuntimeError, "超过大小限制"):
                ServiceTransport(cfg).request("GET", "/files/1", limit=2)
            opener.open.side_effect = HTTPError(req.full_url, 302, "redirect", {}, io.BytesIO(b"private"))
            with self.assertRaisesRegex(RuntimeError, "^服务返回HTTP 302$"):
                ServiceTransport(cfg).request("GET", "/files/1")

    def test_relay_retries_only_reads_and_never_http_rejections(self):
        """无参数；中继可重试断开的 GET，写入和明确 HTTP 拒绝只发一次。"""
        cfg = {"baseURL": "http://127.0.0.1:9001/v1", "timeoutSeconds": 90}
        with patch.object(JsonHttpClient, "_build_opener") as build, patch("kernel.transport.HttpJson.time.sleep"):
            opener = build.return_value
            response = MagicMock()
            response.__enter__.return_value.read.return_value = b"ok"
            opener.open.side_effect = [URLError("offline"), TimeoutError(), response]
            relay = RelayBusinessClient(cfg)
            self.assertEqual(relay.request_hub("GET", "/tasks/one"), b"ok")
            self.assertEqual(opener.open.call_count, 3)
            self.assertEqual(opener.open.call_args.kwargs["timeout"], 60)
            opener.open.reset_mock()
            opener.open.side_effect = URLError("offline")
            with self.assertRaises(URLError):
                relay.request_hub("POST", "/tasks", b"request")
            opener.open.assert_called_once()
            opener.open.reset_mock()
            opener.open.side_effect = HTTPError(cfg["baseURL"], 401, "denied", {}, io.BytesIO(b""))
            with self.assertRaises(HTTPError):
                relay.request_hub("GET", "/tasks/one")
            opener.open.assert_called_once()

    def test_direct_transport_does_not_follow_redirect(self):
        """无参数；真实回环服务收到一次请求，重定向目标不会被访问。"""
        paths = []

        class RedirectHandler(BaseHTTPRequestHandler):
            """只返回一个指向同一回环服务的重定向。"""

            def do_GET(self):
                """无参数；记录请求路径，返回 302。"""
                paths.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/not-requested")
                self.end_headers()

        with ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                cfg = {"baseURL": f"http://127.0.0.1:{server.server_port}/v1", "timeoutSeconds": 5}
                with self.assertRaisesRegex(RuntimeError, "^服务返回HTTP 302$"):
                    ServiceTransport(cfg).request("GET", "/redirect")
            finally:
                server.shutdown()
                thread.join(5)
        self.assertEqual(paths, ["/v1/redirect"])
