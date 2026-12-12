"""功能：验证服务器控制台服务纳入统一 ServiceCatalog。

实现：检查默认目录、示例配置和核心服务转发均使用目录登记的控制台地址。
注册参数：无。测试使用临时配置与内存替身，不启动真实服务、不读生产凭据。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kernel.registry.ServiceCatalog import ServiceCatalog
from coreService.CoreServiceHost import CoreServiceHost


class ConsoleCatalogTests(unittest.TestCase):
    """控制台目录与核心转发的回归测试。"""

    def test_console_default_is_registered_without_v1_suffix(self):
        """验证默认控制台地址登记为 3082 且不附加业务 API 路径。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "serviceConfig.json"
            config.write_text(json.dumps({"version": 1, "services": {}}), encoding="utf-8")
            catalog = ServiceCatalog(config, root=root)
            entry = catalog.get_service("console")
            self.assertEqual(entry["baseURL"], "http://127.0.0.1:3082")
            self.assertEqual(entry["port"], 3082)

    def test_core_request_uses_registered_upstream(self):
        """验证核心 HTTP 转发读取 core.upstreamURL，不维护第二份默认端口。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "serviceConfig.json"
            config.write_text(json.dumps({
                "version": 1,
                "services": {"core": {
                    "baseURL": "http://127.0.0.1:8790/v1",
                    "upstreamURL": "http://127.0.0.1:19382",
                    "management": "managed",
                    "timeoutSeconds": 30,
                }},
            }), encoding="utf-8")
            catalog = ServiceCatalog(config, root=root)
            host = object.__new__(CoreServiceHost)
            host.name = "core"
            host.cfg = catalog.get_service("core")
            with patch("coreService.CoreServiceHost.ServiceTransport") as transport:
                host.core_request("GET", "/api/health")
                self.assertEqual(transport.call_args.args[0]["baseURL"], "http://127.0.0.1:19382")

    def test_core_request_rejects_missing_registration(self):
        """验证缺失目录登记时显式失败，避免回退到隐藏端口。"""
        host = object.__new__(CoreServiceHost)
        host.name = "core"
        host.cfg = {"baseURL": "http://127.0.0.1:8790/v1"}
        with self.assertRaisesRegex(ValueError, "upstreamURL"):
            host.core_request("GET", "/api/health")


if __name__ == "__main__":
    unittest.main()
