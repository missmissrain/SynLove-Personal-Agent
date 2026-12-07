"""功能：验证官方 QQ 发送适配器迁移公共 HTTP 后的失败与召回协议。

实现：本机 HTTP 假 QQ 接口执行令牌请求和消息投递，所有凭据为临时夹具。
注册参数：无，不连接 QQ 平台。
"""

import json
import tempfile
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from channels.OfficialQqSender import OfficialQqSender


class OfficialQqTransportTests(unittest.TestCase):
    """真实 HTTP 覆盖官方适配器的编码、鉴权与两次发送。"""

    @contextmanager
    def qq_server(self, replies, allow_wakeup=True):
        """replies 为发送响应列表，allow_wakeup 为召回开关；返回发送器与接收请求。"""
        requests = []

        class Handler(BaseHTTPRequestHandler):
            """本机令牌与消息接口。"""

            def do_POST(self):
                """无参数；记录 JSON 请求并依次返回预设发送结果。"""
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append((self.path, body, dict(self.headers)))
                status, value = (200, {'access_token': 'fake-token'}) if self.path == '/token' else replies.pop(0)
                raw = json.dumps(value).encode() if isinstance(value, dict) else value
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                """args 为访问日志参数；测试保持静默。"""

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = 'http://127.0.0.1:%d' % server.server_port
        try:
            with tempfile.TemporaryDirectory() as tmp:
                secrets = Path(tmp) / 'secrets.json'
                secrets.write_text(json.dumps({'qq': {'appId': 'test', 'clientSecret': 'test'}}), encoding='utf-8')
                with patch('channels.OfficialQqSender.TOKEN_URL', base + '/token'), \
                        patch('channels.OfficialQqSender.SEND_URL', base + '/users/{openid}/messages'):
                    yield OfficialQqSender(secrets, 'user/a?中', allow_wakeup), requests
        finally:
            server.shutdown()
            server.server_close()
            worker.join(2)

    def test_success_has_encoded_recipient_and_qqbot_token(self):
        """无参数；成功回执包含消息编号，接收者独立编码为路径段且使用 QQBot 鉴权。"""
        with self.qq_server([(200, {'id': 'sent'})]) as (sender, requests):
            result = sender.push('你好')
            self.assertEqual((result['state'], result['id']), ('delivered', 'sent'))
            path, body, headers = requests[-1]
            self.assertEqual(path, '/users/user%2Fa%3F%E4%B8%AD/messages')
            self.assertEqual(body['content'], '你好')
            self.assertEqual(headers['Authorization'], 'QQBot fake-token')

    def test_retry_code_triggers_wakeup_once(self):
        """无参数；HTTP 错误正文中的召回码触发一次 is_wakeup 重试。"""
        with self.qq_server([(403, {'code': 40034100, 'message': 'quota'}), (200, {'id': 'wake'})]) as (sender, requests):
            result = sender.push('你好')
            self.assertEqual(result['mode'], 'wakeup')
            self.assertEqual(result['id'], 'wake')
            self.assertNotIn('is_wakeup', requests[1][1])
            self.assertTrue(requests[2][1]['is_wakeup'])

    def test_disabled_wakeup_preserves_error(self):
        """无参数；禁用召回后只尝试一次，保留错误正文。"""
        with self.qq_server([(403, {'code': 40034100, 'message': 'quota'})], False) as (sender, requests):
            result = sender.push('你好')
            self.assertFalse(result['ok'])
            self.assertIn('quota', result['detail'])
            self.assertEqual(len(requests), 2)

    def test_non_json_error_is_reported(self):
        """无参数；非 JSON 错误正文仍可报告，关闭召回时不重复发送。"""
        with self.qq_server([(502, b'bad gateway')], False) as (sender, _):
            result = sender.push('你好')
            self.assertFalse(result['ok'])
            self.assertIn('HTTP 502', result['detail'])
            self.assertIn('bad gateway', result['detail'])
