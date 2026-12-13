"""功能：验证公共二进制 HTTP 客户端提供可关闭的流式响应对象。"""
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from kernel.transport.BinaryHttpClient import BinaryHttpClient


class BinaryHttpClientTests(unittest.TestCase):
    """验证流式响应的状态、头部、分块读取和关闭语义。"""

    def test_open_response_preserves_stream_interface(self):
        """无参数；上游 SSE 类响应可由调用方逐块读取并用上下文关闭。"""
        received = []
        class Handler(BaseHTTPRequestHandler):
            """隔离测试 HTTP 处理器。"""
            def do_POST(self):
                """无参数；先完整接收POST正文，避免Windows关闭未读套接字时重置响应。"""
                received.append(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                body = b"data: one\n\ndata: two\n\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                """无参数；测试不输出访问日志。"""
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = BinaryHttpClient("http://127.0.0.1:%d" % server.server_port,
                                      timeout=5, proxy=False, redirect=False)
            with client.open_response("/stream", body=b"{}", content_type="application/json") as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers.get_content_type(), "text/event-stream")
                self.assertEqual(response.read1(8), b"data: on")
                self.assertIn(b"data: two", response.read())
            self.assertEqual(received, [b"{}"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)


if __name__ == "__main__":
    unittest.main()
