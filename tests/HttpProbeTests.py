"""功能：回归能力探针的真实状态码、错误正文和公共传输契约。

实现：临时本机 HTTP 服务产生不同状态、中文 JSON 与超限响应。
注册参数：无，测试仅绑定回环临时端口。
"""

import json
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from kernel.transport.HttpJson import JsonHttpClient
from verification.HttpProbe import HttpProbe


class HttpProbeTests(unittest.TestCase):
    """验证统一传输后的 HTTP 探测与原调用方兼容。"""

    @contextmanager
    def response_server(self, status, body):
        """status/body 为预设状态和字节正文；提供临时地址及实际接收请求。"""
        requests = []

        class Handler(BaseHTTPRequestHandler):
            """测试服务只响应指定内容并收集请求。"""

            def do_GET(self):
                """无参数；记录请求头和正文并返回预设响应。"""
                requests.append((dict(self.headers), self.rfile.read(int(self.headers.get('Content-Length', 0)))))
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_POST = do_GET

            def log_message(self, *args):
                """args 为服务日志字段；测试不输出访问日志。"""

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield 'http://127.0.0.1:%d' % server.server_port, requests
        finally:
            server.shutdown()
            server.server_close()
            worker.join(2)

    def test_created_and_post_payload(self):
        """无参数；201 状态和中文请求不被改写，也不添加空 Bearer 凭据。"""
        with self.response_server(201, b'{"created":true}') as (url, requests):
            self.assertEqual(HttpProbe().post_json(url, {'text': '测试'}), (201, {'created': True}, ''))
            self.assertEqual(json.loads(requests[0][1]), {'text': '测试'})
            self.assertNotIn('Authorization', requests[0][0])

    def test_empty_success_keeps_status(self):
        """无参数；204 的空正文继续返回空文本及真实状态。"""
        with self.response_server(204, b'') as (url, _):
            self.assertEqual(HttpProbe().get_json(url), (204, '', ''))

    def test_error_body_is_preserved(self):
        """无参数；404/503 的 JSON 诊断正文和状态完整返回。"""
        for status in (404, 503):
            with self.subTest(status=status), self.response_server(status, b'{"error":"offline"}') as (url, _):
                self.assertEqual(HttpProbe().get_json(url), (status, {'error': 'offline'}, 'HTTP %d' % status))

    def test_shared_bytes_api_still_raises_http_errors(self):
        """无参数；已有 request_bytes 调用方继续收到 HTTP 错误，安全模式只暴露状态。"""
        with self.response_server(503, b'private body') as (url, _):
            with self.assertRaisesRegex(RuntimeError, 'HTTP 503'):
                JsonHttpClient(token=None).request_bytes('GET', url, safe_errors=True)

    def test_error_body_limit_is_enforced(self):
        """无参数；探针读取错误正文时也遵守公共层响应上限。"""
        with self.response_server(503, b'12345') as (url, _):
            probe = HttpProbe()
            probe.client.limit = 4
            status, data, error = probe.get_json(url)
            self.assertEqual(status, 0)
            self.assertIsNone(data)
            self.assertIn('响应过大', error)
