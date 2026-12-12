"""功能：验证维护 CLI 定位只查询终端服务登记的服务器本机设备。
实现：注入终端网关，检查目标身份、软件候选筛选及未知回执的失败语义。
注册参数：无；不连接真实设备，也不执行候选文件。
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from maintenance.SoftwareCommandResolver import SoftwareCommandResolver


class SoftwareCommandResolverTests(unittest.TestCase):
    """维护侧软件定位的终端归属回归。"""

    def test_uses_registered_host_device(self):
        """hostDeviceId 为终端健康回执；必须向该设备发软件查询。"""
        gateway = Mock()
        gateway.client.return_value.request_json.return_value = {
            "ok": True, "protocol": "synlove-terminal-v1", "hostDeviceId": "server-test"
        }
        gateway.dispatch.return_value = {
            "ok": True, "candidates": [
                {"path": "C:/Tools/opencode-cli.exe", "source": "config"}
            ]
        }
        with tempfile.TemporaryDirectory() as root, patch(
                "maintenance.SoftwareCommandResolver.TerminalGateway", return_value=gateway):
            value = SoftwareCommandResolver(Path(root)).resolve_command("opencode")
        self.assertEqual(value, str(Path("C:/Tools/opencode-cli.exe")))
        gateway.dispatch.assert_called_once_with("server-test", "software",
                                                 {"name": "opencode"}, nested=True)

    def test_unknown_terminal_result_fails(self):
        """终端未确认执行时不得把空候选当成可用 CLI。"""
        gateway = Mock()
        gateway.client.return_value.request_json.return_value = {
            "ok": True, "protocol": "synlove-terminal-v1", "hostDeviceId": "server-test"
        }
        gateway.dispatch.return_value = {"ok": False, "pending": True}
        with tempfile.TemporaryDirectory() as root, patch(
                "maintenance.SoftwareCommandResolver.TerminalGateway", return_value=gateway):
            with self.assertRaises(RuntimeError):
                SoftwareCommandResolver(Path(root)).resolve_command("codex")
