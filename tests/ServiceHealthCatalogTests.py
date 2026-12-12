"""功能：验证服务健康探针保留 ServiceCatalog 登记的完整 URL。

实现：注入目录替身与 HTTP 探针，确认目录服务被展开为健康请求。
注册参数：无；测试方法使用内存替身。
"""

import unittest
from unittest.mock import MagicMock, patch


class ServiceHealthCatalogTests(unittest.TestCase):
    """服务健康探针目录边界回归。"""

    def test_catalog_services_preserve_urls(self):
        """无参数；协议、主机、代理路径及默认端口均按登记保留。"""
        from verification.Probes import ServiceHealthProbe as module
        catalog = MagicMock()
        catalog.return_value.get_service.side_effect = lambda name: {
            "channels": {"baseURL": "http://127.0.0.1:18805/v1",
                         "weixinAdminURL": "http://127.0.0.1:18881",
                         "voiceBaseURL": "http://127.0.0.1:18812",
                         "terminalAdminURL": "http://127.0.0.1:18864"},
            "core": {"webURL": "http://127.0.0.1:18880", "baseURL": "https://core.example/proxy/v1"},
            "facts": {"baseURL": "http://127.0.0.1:18802/v1"},
            "proactive": {"baseURL": "http://127.0.0.1:18820/v1"},
            "plugins": {"baseURL": "http://127.0.0.1:18830"},
            "primaryAgent": {"baseURL": "http://127.0.0.1:18813"},
            "terminal": {"baseURL": "http://terminal.example/relay"},
            "modelhub": {"baseURL": "https://models.example/m/v1"},
            "console": {"baseURL": "http://console.example/console"},
        }[name]
        probe = module.ServiceHealthProbe("G:/fixture", MagicMock(), {})
        with patch.object(module, "ServiceCatalog", catalog):
            rows = probe._services()
        self.assertEqual(rows[0][1], "http://127.0.0.1:18881/")
        self.assertEqual(rows[2][1], "http://127.0.0.1:18802/health")
        self.assertEqual(rows[8][1], "http://terminal.example/relay/health")
        self.assertEqual(rows[9][1], "https://core.example/proxy/health")
        self.assertEqual(rows[10][1], "https://models.example/m/health")
        self.assertEqual(rows[11][1], "http://console.example/console/health")


if __name__ == "__main__":
    unittest.main()
