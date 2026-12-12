"""功能：验证语音健康探测统一 HTTP 出口后的状态与鉴权协议。

实现：注入服务目录和凭据夹具，覆盖 TTS/ASR 就绪、404 与传输失败。
注册参数：无，不读取私有凭据或调用模型。
"""

import unittest
from unittest.mock import Mock, patch

from verification.Probes.VoiceProbe import VoiceProbe


class VoiceProbeTests(unittest.TestCase):
    """验证健康查询按原服务地址和鉴权发出。"""

    def probe_services(self, replies):
        """replies 为两个健康响应元组；返回探测结果和注入 HTTP 客户端。"""
        http = Mock()
        http.get_json.side_effect = replies
        with patch('kernel.registry.ServiceCatalog.ServiceCatalog') as catalog, \
                patch('kernel.security.ServiceCredential.ServiceCredential.resolve_key', return_value='fixture'):
            catalog.return_value.get_service.side_effect = [
                {'baseURL': 'http://127.0.0.1:7862/v1'},
                {'baseURL': 'http://127.0.0.1:8081/v1'}]
            result = VoiceProbe('.', http, {})._services()
        return result, http

    def test_services_and_credentials(self):
        """无参数；健康查询使用统一客户端并携带内存凭据，地址不重复拼接 v1。"""
        result, http = self.probe_services([(200, {}, ''), (200, {}, '')])
        self.assertTrue(result.ok)
        self.assertEqual(http.get_json.call_args_list[0].args, ('http://127.0.0.1:7862/health',))
        self.assertEqual(http.get_json.call_args_list[1].args, ('http://127.0.0.1:8081/v1/models',))
        self.assertEqual(http.get_json.call_args_list[0].kwargs,
                         {'timeout': 10, 'headers': {'Authorization': 'Bearer fixture'}})
        self.assertNotIn('fixture', result.detail)

    def test_asr_missing_route_is_accepted(self):
        """无参数；保留 ASR 返回 404 视作服务可达的既有口径。"""
        result, _ = self.probe_services([(200, {}, ''), (404, {}, 'HTTP 404')])
        self.assertTrue(result.ok)

    def test_network_and_auth_failures_are_visible(self):
        """无参数；网络失败与鉴权失败都导致探测失败，并保留诊断。"""
        result, _ = self.probe_services([(401, {}, 'HTTP 401'), (0, None, 'ConnectionRefusedError')])
        self.assertFalse(result.ok)
        self.assertIn('HTTP 401', result.detail)
        self.assertIn('ConnectionRefusedError', result.detail)
