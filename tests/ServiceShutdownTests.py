"""停服验收回归：覆盖响应中断但端口已释放，以及身份不明的端口仍占用的情况。
参数：unittest；只使用模拟传输和端口，不关闭真实服务。
"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
from microServices.ServiceManager import ServiceManager


class ServiceShutdownTests(unittest.TestCase):
    """停服结果以实际端口为准，远程服务始终不受本机退出影响。"""

    def make_manager(self, management="managed"):
        """management 为服务归属；创建仅包含测试端点的管理器。"""
        registry = SimpleNamespace(get_service=lambda name: {
            "management": management, "host": "127.0.0.1", "port": 19999})
        return ServiceManager(registry=registry)

    def test_aborted_shutdown_response_with_released_port_is_success(self):
        """Windows 停服响应被中断，但监听确实已释放，应返回成功。"""
        manager = self.make_manager()
        with patch.object(manager, "is_ready", return_value=True), \
                patch("microServices.ServiceManager.ServiceTransport") as transport, \
                patch("microServices.ServiceManager.socket.create_connection", side_effect=OSError):
            transport.return_value.request.side_effect = ConnectionAbortedError()
            self.assertTrue(manager.stop_service("session"))

    def test_unhealthy_occupied_port_is_not_success(self):
        """无法验证身份但端口仍监听时必须报错，不能当成已停止。"""
        manager = self.make_manager()
        with patch.object(manager, "is_ready", return_value=False), \
                patch("microServices.ServiceManager.socket.create_connection", return_value=MagicMock()):
            with self.assertRaisesRegex(RuntimeError, "端口仍被占用"):
                manager.stop_service("session")

    def test_external_service_is_not_stopped(self):
        """退出本机程序不会向远程服务发送停服命令。"""
        manager = self.make_manager("external")
        with patch("microServices.ServiceManager.ServiceTransport") as transport:
            self.assertFalse(manager.stop_service("session"))
            transport.assert_not_called()

    def test_managed_shutdown_includes_public_plugin_service(self):
        """无参数；统一停栈必须关闭公共插件服务，不能只停迁移期业务端点。"""
        manager = self.make_manager()
        names = []
        with patch.object(manager, "stop_service", side_effect=lambda name: names.append(name) or False):
            result = manager.stop_managed_services()
        self.assertFalse(any(result.values()))
        self.assertEqual(names[0], "proactive")
        self.assertEqual(names[-1], "console")
        self.assertLess(names.index("facts"), names.index("console"))
        self.assertEqual(set(result), {"plugins", "session", "proactive", "terminal", "channels", "facts", "console"})

    def test_shutdown_failure_still_attempts_remaining_services(self):
        """无参数；主动服务与并发消费者失败后仍须尝试停止事实服务，并报告失败身份。"""
        manager = self.make_manager()
        names = []

        def stop(name):
            """name 为服务名；记录调用顺序并模拟两个服务关闭失败。"""
            names.append(name)
            if name in ("proactive", "plugins"):
                raise RuntimeError(name + " failed")
            return True

        with patch.object(manager, "stop_service", side_effect=stop):
            with self.assertRaisesRegex(RuntimeError, "proactive.*plugins"):
                manager.stop_managed_services()
        self.assertEqual(names[0], "proactive")
        self.assertEqual(names[-1], "console")
        self.assertLess(names.index("facts"), names.index("console"))
        self.assertEqual(set(names), {"plugins", "session", "proactive", "terminal", "channels", "facts", "console"})
