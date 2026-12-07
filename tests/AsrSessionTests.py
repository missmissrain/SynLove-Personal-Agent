"""功能：验证 ASR 会话接公共进程层后的服务启动边界。

实现：注入端口探测、计划任务结果和 WebSocket 预热，避免启动真实模型。
注册参数：无，使用临时根目录。
"""

import tempfile
import unittest
from unittest.mock import Mock, patch

from channels.AsrSession import AsrSession


class AsrSessionTests(unittest.TestCase):
    """验证已运行、拉起失败、超时和预热回执。"""

    def setUp(self):
        """无参数；初始化临时会话及进程执行夹具。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.session = AsrSession(self.temp.name, {'asrStreamingURL': 'ws://127.0.0.1:10095'})
        self.session.manager = Mock()

    def test_running_service_is_reused(self):
        """无参数；已监听时复用服务，不触发任务。"""
        with patch.object(self.session, '_port_open', return_value=True):
            self.assertFalse(self.session._ensure_running('ws://[::1]:10095'))
        self.session.manager.run.assert_not_called()

    def test_start_then_wait_for_port(self):
        """无参数；公共执行器启动固定任务后等待原地址就绪。"""
        self.session.manager.run.return_value.returncode = 0
        with patch.object(self.session, '_port_open', side_effect=[False, True]) as port:
            self.assertTrue(self.session._ensure_running('ws://127.0.0.1:10095'))
        self.assertEqual(port.call_args.args, ('127.0.0.1', 10095))
        self.session.manager.run.assert_called_once_with(
            ['schtasks', '/run', '/tn', 'SynLove-StreamingAsr'], timeout=30)

    def test_task_failure_is_explicit(self):
        """无参数；任务启动失败回报退出码。"""
        self.session.manager.run.return_value.returncode = 7
        with patch.object(self.session, '_port_open', return_value=False):
            with self.assertRaisesRegex(RuntimeError, '退出码 7'):
                self.session._ensure_running('ws://127.0.0.1:10095')

    def test_port_timeout_is_explicit(self):
        """无参数；任务已提交而端口持续未就绪时报告超时。"""
        self.session.manager.run.return_value.returncode = 0
        with patch.object(self.session, '_port_open', return_value=False):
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
