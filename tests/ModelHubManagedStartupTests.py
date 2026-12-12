"""功能：验证 Core 启动前的受管 Models 服务启动路径。
实现：使用隔离目录和进程替身检查实际启动命令、地址与源码根，不启动模型。
注册参数：无；模型和 Core 真实进程均由替身隔离。
"""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from kernel.registry.ServiceCatalog import ServiceCatalog
from microServices.ServiceManager import ServiceManager


class ModelHubManagedStartupTests(unittest.TestCase):
    """Models 服务由统一 ProcessManager 受管，Core 使用同版本源码。"""

    def test_modelhub_starts_from_registered_backend_root(self):
        """无参数；受管 ModelHub 从后台仓入口启动，并注入当前 Core 根。"""
        with tempfile.TemporaryDirectory() as folder:
            parent = Path(folder)
            root = parent / "personal-agent"
            backend = parent / "backend-service"
            (root / "config").mkdir(parents=True)
            (backend / "modelHub").mkdir(parents=True)
            (backend / "modelHub/runModelHub.py").write_text("", encoding="utf-8")
            path = root / "config/serviceConfig.json"
            path.write_text(json.dumps({"version": 1, "services": {
                "modelhub": {"baseURL": "http://127.0.0.1:18810",
                             "management": "managed", "root": "../backend-service"}}}),
                encoding="utf-8")
            catalog = ServiceCatalog(path, root=root)
            manager = ServiceManager(root, catalog)
            child = SimpleNamespace(pid=1234, wait=Mock(), poll=Mock(return_value=None))
            with patch.object(manager, "is_ready", side_effect=[False, False, True]), \
                    patch.object(manager.processes, "spawn", return_value=child) as spawn, \
                    patch("microServices.ServiceManager.socket.create_connection",
                          side_effect=ConnectionRefusedError), \
                    patch("microServices.ServiceManager.threading.Thread"):
                manager.ensure_service("modelhub")
            spec = spawn.call_args.args[0]
            self.assertEqual(spec.name, "service-modelhub")
            self.assertEqual(spec.cwd, str(backend.resolve()))
            self.assertIn("modelHub.runModelHub", spec.command)
            self.assertEqual(spec.env["SYNLOVE_AGENT_ROOT"], str(root.resolve()))


if __name__ == "__main__":
    unittest.main()
