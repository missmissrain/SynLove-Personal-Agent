"""功能：验证 ASR 会话经独立 ModelHub 启动模型后的边界。

实现：注入端口探测、Models 回执和 WebSocket 预热，避免启动真实模型。
注册参数：无，使用临时根目录。
"""

import tempfile
import unittest
from unittest.mock import patch

from channels.AsrSession import AsrSession


class AsrSessionTests(unittest.TestCase):
    """验证已运行、拉起失败、超时和预热回执。"""

    def setUp(self):
        """无参数；初始化临时会话及进程执行夹具。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.session = AsrSession(self.temp.name, {'asrStreamingURL': 'ws://127.0.0.1:10095'})

    def test_running_service_is_reused(self):
        """无参数；已监听时仍由 ModelHub 校验模型身份，不重复启动。"""
        with patch('channels.AsrSession.ServiceCatalog') as catalog, \
                patch('channels.AsrSession.ModelHub') as modelhub, \
                patch.object(self.session, '_port_open', return_value=True):
            catalog.return_value.get_service.return_value = {"streamingURL": "ws://[::1]:10095"}
            modelhub.return_value.manager.return_value.load.return_value = {"ok": True}
            self.assertFalse(self.session._ensure_running('ws://[::1]:10095'))
        modelhub.return_value.manager.return_value.load.assert_called_once_with('asr-streaming')

    def test_start_then_wait_for_port(self):
        """无参数；Models 启动登记模型后等待原地址就绪。"""
        with patch('channels.AsrSession.ServiceCatalog') as catalog, \
                patch('channels.AsrSession.ModelHub') as modelhub, \
                patch.object(self.session, '_port_open', side_effect=[False, True]) as port:
            catalog.return_value.get_service.return_value = {"streamingURL": "ws://127.0.0.1:10095"}
            modelhub.return_value.manager.return_value.load.return_value = {"ok": True}
            self.assertTrue(self.session._ensure_running('ws://127.0.0.1:10095'))
        self.assertEqual(port.call_args.args, ('127.0.0.1', 10095))
        modelhub.return_value.manager.return_value.load.assert_called_once_with('asr-streaming')

    def test_task_failure_is_explicit(self):
        """无参数；Models 拒绝启动时保留可诊断错误。"""
        with patch('channels.AsrSession.ServiceCatalog') as catalog, \
                patch('channels.AsrSession.ModelHub') as modelhub, \
                patch.object(self.session, '_port_open', return_value=False):
            catalog.return_value.get_service.return_value = {"streamingURL": "ws://127.0.0.1:10095"}
            modelhub.return_value.manager.return_value.load.return_value = {"ok": False, "error": "模型目录缺失"}
            with self.assertRaisesRegex(RuntimeError, '模型目录缺失'):
                self.session._ensure_running('ws://127.0.0.1:10095')

    def test_port_timeout_is_explicit(self):
        """无参数；Models 确认加载但端口持续未就绪时报告超时。"""
        with patch('channels.AsrSession.ServiceCatalog') as catalog, \
                patch('channels.AsrSession.ModelHub') as modelhub, \
                patch.object(self.session, '_port_open', return_value=False):
            catalog.return_value.get_service.return_value = {"streamingURL": "ws://127.0.0.1:10095"}
            modelhub.return_value.manager.return_value.load.return_value = {"ok": True}
            with self.assertRaisesRegex(RuntimeError, '未监听'):
                self.session._ensure_running('ws://127.0.0.1:10095', wait_seconds=0)

    def test_open_returns_warmed_endpoint(self):
        """无参数；预热成功回执携带原 WebSocket 地址，并沿用 120 秒模型就绪等待。"""
        with patch.object(self.session, '_ensure_running', return_value=True), \
                patch('channels.AsrSession.StreamingAsrClient') as client:
            result = self.session.open()
            self.assertEqual(result['ws'], 'ws://127.0.0.1:10095')
            self.assertTrue(result['ready'])
            self.assertTrue(result['launched'])
            client.return_value.warm.assert_called_once_with(timeout=120)
