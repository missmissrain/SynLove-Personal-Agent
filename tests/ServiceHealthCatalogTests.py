"""功能：验证服务健康探针使用 ServiceCatalog 登记的端口。

实现：注入目录替身与 HTTP 探针，确认目录服务被展开为健康请求。
注册参数：无；测试方法使用内存替身。
"""

import unittest
from unittest.mock import MagicMock, patch


class ServiceHealthCatalogTests(unittest.TestCase):
    """服务健康探针目录边界回归。"""

    def test_catalog_services_expand_to_ports(self):
        """验证已登记服务不再从固定端口表读取。"""
        from verification.Probes import ServiceHealthProbe as module
        catalog = MagicMock()
        catalog.return_value.get_service.side_effect = lambda name: {
            "channels": {"baseURL": "http://127.0.0.1:18805/v1",
                         "weixinAdminURL": "http://127.0.0.1:18881",
                         "voiceBaseURL": "http://127.0.0.1:18812",
                         "terminalAdminURL": "http://127.0.0.1:18864"},
            "core": {"webURL": "http://127.0.0.1:18880"},
            "facts": {"baseURL": "http://127.0.0.1:18802/v1"},
            "proactive": {"baseURL": "http://127.0.0.1:18820/v1"},
            "plugins": {"baseURL": "http://127.0.0.1:18830"},
            "primaryAgent": {"baseURL": "http://127.0.0.1:18813"},
        }[name]
        probe = module.ServiceHealthProbe("G:/fixture", MagicMock(), {})
        with patch.object(module, "ServiceCatalog", catalog):
            rows = probe._services()
        self.assertEqual(rows[0][1], 18881)
        self.assertEqual(rows[1][1], 18880)
        self.assertEqual(rows[2][1], 18802)
        self.assertEqual(rows[3][1], 18805)
        self.assertEqual(rows[4][1], 18812)
        self.assertEqual(rows[5][1], 18820)
        self.assertEqual(rows[6][1], 18830)
        self.assertEqual(rows[7][1], 18813)
        self.assertEqual(rows[8][1], 18864)
        self.assertNotIn(3425, [row[1] for row in rows])


if __name__ == "__main__":
    unittest.main()
