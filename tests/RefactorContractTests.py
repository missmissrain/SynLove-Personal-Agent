"""功能：重构契约测试——设备目录、预演在线判断、Core 与终端进程隔离。

注册参数：无；使用临时目录与 mock，不访问网络、不依赖生产配置。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rehearsal.UsageInference import UsageInference


def _bridge(root, payload=None):
    """root 为临时仓库；写入最小终端桥接配置并返回配置路径。"""
    config = root / "config"
    config.mkdir(parents=True, exist_ok=True)
    path = config / "terminalConnection.json"
    path.write_text(json.dumps(payload or {"adminURL": "http://127.0.0.1:17864",
                                           "adminToken": "token"}), encoding="utf-8")
    return path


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


class TerminalSeparationTests(unittest.TestCase):
    """Core 构造不启动设备端口，终端编排仅在明确配置后运行。"""

    def test_core_does_not_start_terminal_runtime(self):
        """有旧终端桥接配置时，Core 创建仍不触碰终端进程或管理端口。"""
        from kernel.registry.ServiceCatalog import ServiceCatalog
        from coreService.CoreServiceHost import CoreServiceHost
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _bridge(root)
            config = root / "config/serviceConfig.json"
            config.write_text(json.dumps({"version": 1, "services": {
                "core": {"baseURL": "http://127.0.0.1:8790/v1", "management": "managed",
                         "timeoutSeconds": 5}}}), encoding="utf-8")
            with patch("terminalService.TerminalRuntime.TerminalRuntime.start_runtime") as starter:
                host = CoreServiceHost("core", ServiceCatalog(path=config, root=root), root=root)
                try:
                    starter.assert_not_called()
                finally:
                    host.close()

    def test_terminal_startup_requires_bridge(self):
        """终端配置缺失时编排器跳过，独立入口显式报错且不抢占服务锁。"""
        from services.StartupServices import StartupServices
        from terminalService.RunTerminalService import RunTerminalService
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(StartupServices(root).start_terminal_service({}, None),
                             {"state": "not_configured"})
            with self.assertRaises(FileNotFoundError):
                RunTerminalService(root).run()
            self.assertFalse((root / "runtime/terminalService/service.lock").exists())

    def test_server_host_does_not_claim_client_listener(self):
        """无参数；服务器本机设备继承服务端身份和权限，设备客户端令牌与端口不流入宿主。"""
        from terminalService.TerminalRuntime import TerminalRuntime
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = TerminalRuntime(root)
            host = runtime.host_config({"runtimeDir": str(root / "server"), "hostDeviceId": "host",
                                        "hostShellEnabled": True, "adminToken": "admin"},
                                       {"deviceId": "client", "token": "client-secret",
                                        "port": 17863, "ffplay": "player"})
            self.assertEqual(host["deviceId"], "host")
            self.assertTrue(host["shellEnabled"])
            self.assertEqual(host["runtimeDir"], str(root / "server"))
            self.assertEqual(host["ffplay"], "player")
            self.assertNotIn("token", host)
            self.assertNotIn("port", host)


if __name__ == "__main__":
    unittest.main()

