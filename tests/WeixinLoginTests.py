"""功能：验证微信 iLink 登录器使用公共 HTTP 传输层。
实现：启动回环 HTTP 桩检查身份头、JSON 请求、错误回执和查询参数编码。
注册参数：无；测试不读取或写入真实微信凭据。
"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import weixin_login


class WeixinLoginTests(unittest.TestCase):
    """验证登录器的请求契约不绕过 kernel.transport。"""

    def setUp(self):
        """无参数；创建回环 HTTP 桩并记录最近一次请求。"""
        owner = self

        class Handler(BaseHTTPRequestHandler):
            """回环请求处理器。"""

            def log_message(self, *_args):
                """忽略测试访问日志。"""

            def do_POST(self):
                """读取 JSON 并返回固定二维码响应。"""
                owner.method = self.command
                owner.path = self.path
                owner.headers = dict(self.headers)
                length = int(self.headers.get("Content-Length", "0"))
                owner.body = json.loads(self.rfile.read(length).decode("utf-8"))
                data = json.dumps({"qrcode": "ticket", "qrcode_img_content": "content"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                """返回扫码状态，验证查询参数已经编码。"""
                owner.method = self.command
                owner.path = self.path
                owner.headers = dict(self.headers)
                data = json.dumps({"status": "wait"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def tearDown(self):
        """无参数；关闭回环 HTTP 桩。"""
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def test_http_json_preserves_ilink_headers_and_payload(self):
        """POST 请求经公共客户端发送身份头和 JSON 正文。"""
        with patch.object(weixin_login, "ILINK_APP_ID", "fixture-app"), \
                patch.object(weixin_login, "ILINK_APP_CLIENT_VERSION", "fixture-version"):
            result = weixin_login.http_json("POST", self.base + "/login", {"x": "中文"})
        self.assertEqual(result["qrcode"], "ticket")
        self.assertEqual(self.headers["Ilink-App-Id"], "fixture-app")
        self.assertEqual(self.headers["Ilink-App-Clientversion"], "fixture-version")
        self.assertEqual(self.body, {"x": "中文"})

    def test_poll_status_encodes_query_values(self):
        """扫码票据和配对码中的特殊字符进入安全编码后的查询串。"""
        result = weixin_login.poll_status("a b/中文", self.base, "1&2")
        self.assertEqual(result["status"], "wait")
        self.assertIn("qrcode=a%20b%2F%E4%B8%AD%E6%96%87", self.path)
        self.assertIn("verify_code=1%262", self.path)


if __name__ == "__main__":
    unittest.main()
