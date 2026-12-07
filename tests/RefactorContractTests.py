"""功能：重构契约测试——设备目录、预演在线判断、核心服务终端运行时让位。

注册参数：无；使用临时目录与 mock，不访问网络、不依赖生产配置。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rehearsal.UsageInference import UsageInference
from services.DeviceDirectory import DeviceDirectory
from kernel.transport.HttpJson import JsonHttpClient


def _bridge(root, payload=None):
    """root 为临时仓库；写入最小终端桥接配置并返回配置路径。"""
    config = root / "config"
    config.mkdir(parents=True, exist_ok=True)
    path = config / "terminalConnection.json"
    path.write_text(json.dumps(payload or {"adminURL": "http://127.0.0.1:17864",
                                           "adminToken": "token"}), encoding="utf-8")
    return path


class DeviceDirectoryTests(unittest.TestCase):
    """设备在线状态必须来自设备管理接口，不读快照文件。"""

    def test_online_ids_from_admin_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _bridge(root)
            with patch.object(JsonHttpClient, "request_json", return_value={
                    "ok": True,
                    "devices": [{"id": "pcOne", "online": True}, {"id": "phone", "online": False}]}):
                directory = DeviceDirectory(root)
                self.assertEqual(directory.online_ids(), {"pcOne"})
                self.assertEqual(len(directory.list_devices()), 2)

    def test_unreachable_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _bridge(root)
            with patch.object(JsonHttpClient, "request_json", side_effect=OSError("refused")):
                self.assertEqual(DeviceDirectory(root).online_ids(), set())

    def test_missing_bridge_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                DeviceDirectory(Path(tmp)).online_ids()


class UsageInferenceOnlineTests(unittest.TestCase):
    """预演在线判断由 Facts 提供。"""

    def test_online_devices_delegates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _bridge(root)
            inference = UsageInference(root, {"appCatalog": [], "devices": {}})
            with patch("rehearsal.UsageInference.facts_client") as facts:
                facts.return_value.devices.return_value = {"devices": [{"id": "pcOne", "online": True}]}
                self.assertEqual(inference.online_devices(), {"pcOne"})

    def test_offline_windows_app_is_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _bridge(root)
            config = {"appCatalog": [{"name": "微信", "device": "pcOne", "kind": "windows"}],
                      "devices": {"pcOne": {"kind": "windows"}}}
            inference = UsageInference(root, config)
            with patch("rehearsal.UsageInference.facts_client") as facts, \
                    patch.object(UsageInference, "task_texts", return_value=[]), \
                    patch.object(UsageInference, "timeline_texts", return_value=[]), \
                    patch.object(UsageInference, "graph_text", return_value=""), \
                    patch.object(UsageInference, "score", return_value={"微信": (3.0, 1, 0)}):
                facts.return_value.devices.return_value = {"devices": []}
                rows = inference.candidates(packages=None, state={})
            self.assertEqual(len(rows), 1)
            self.assertFalse(rows[0]["available"])
            self.assertEqual(rows[0]["reason"], "设备离线")
            self.assertFalse(rows[0]["ready"])


class TerminalRuntimeGuardTests(unittest.TestCase):
    """核心服务与独立终端服务争用端口时，核心只记录不崩溃。"""

    def _host(self, root, terminal_runtime=True):
        """root 为临时根；返回未执行 __init__ 的 ServiceHost 实例。"""
        from microServices.ServiceHost import ServiceHost
        host = ServiceHost.__new__(ServiceHost)
        host.root = Path(root)
        host.cfg = {"terminalRuntime": terminal_runtime}
        host.terminal_runtime = None
        return host

    def test_port_conflict_keeps_core_alive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _bridge(root)
            host = self._host(root)
            with patch("terminalService.TerminalRuntime.TerminalRuntime.start_runtime",
                       side_effect=OSError("端口被占用")):
                host._ensure_terminal_runtime()
            self.assertIsNone(host.terminal_runtime)
            log = root / "runtime" / "terminal-runtime.log"
            self.assertTrue(log.is_file())
            self.assertIn("终端运行时未启用", log.read_text(encoding="utf-8"))

    def test_disabled_switch_does_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _bridge(root)
            host = self._host(root, terminal_runtime=False)
            with patch("terminalService.TerminalRuntime.TerminalRuntime.start_runtime") as starter:
                host._ensure_terminal_runtime()
            starter.assert_not_called()
            self.assertIsNone(host.terminal_runtime)

    def test_missing_bridge_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = self._host(Path(tmp))
            with patch("terminalService.TerminalRuntime.TerminalRuntime.start_runtime") as starter:
                host._ensure_terminal_runtime()
            starter.assert_not_called()


if __name__ == "__main__":
    unittest.main()

