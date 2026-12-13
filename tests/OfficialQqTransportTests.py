"""功能：验证官方 QQ 发送适配器迁移公共 HTTP 后的失败与召回协议。

实现：本机 HTTP 假 QQ 接口执行令牌请求和消息投递，所有凭据为临时夹具。
注册参数：无，不连接 QQ 平台。
"""

import unittest
from contextlib import contextmanager

from channels.OfficialQqSender import OfficialQqSender
from QqProtocolFixture import QqProtocolFixture


class OfficialQqTransportTests(unittest.TestCase):
    """真实 HTTP 覆盖官方适配器的编码、鉴权与两次发送。"""

    @contextmanager
    def qq_server(self, replies, allow_wakeup=True):
        """replies 为发送响应列表，allow_wakeup 为召回开关；返回发送器与接收请求。"""
        with QqProtocolFixture(replies) as fixture:
            yield OfficialQqSender(fixture.root, 'user/a?中', allow_wakeup), fixture.requests

    def test_success_has_encoded_recipient_and_qqbot_token(self):
        """无参数；成功回执包含消息编号，接收者独立编码为路径段且使用 QQBot 鉴权。"""
        with self.qq_server([(200, {'id': 'sent'})]) as (sender, requests):
            result = sender.push('你好')
            self.assertEqual((result['state'], result['id']), ('delivered', 'sent'))
            path, body, headers = requests[-1]
            self.assertEqual(path, '/v2/users/user%2Fa%3F%E4%B8%AD/messages')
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
        """无参数；禁用召回后只尝试一次，仅返回脱敏状态码。"""
        with self.qq_server([(403, {'code': 40034100, 'message': 'quota'})], False) as (sender, requests):
            result = sender.push('你好')
            self.assertFalse(result['ok'])
            self.assertIn('HTTP 403', result['detail'])
            self.assertEqual(len(requests), 2)

    def test_non_json_error_is_reported(self):
        """无参数；非JSON失败仍保留状态码，关闭召回时不重复发送。"""
        with self.qq_server([(502, b'bad gateway')], False) as (sender, _):
            result = sender.push('你好')
            self.assertFalse(result['ok'])
            self.assertIn('HTTP 502', result['detail'])
            self.assertNotIn('bad gateway', result['detail'])
