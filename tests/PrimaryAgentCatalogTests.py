"""功能：验证主动观察的主人格健康检查读取 ServiceCatalog。

实现：注入目录与 HTTP 客户端替身，确认请求基地址来自 primaryAgent 目录项。
注册参数：无；测试方法使用内存替身。
"""

import unittest
from unittest.mock import MagicMock, patch


class PrimaryAgentCatalogTests(unittest.TestCase):
    """主人格目录边界回归。"""

    def test_screen_initiative_uses_primary_agent_catalog(self):
        """验证主动观察不维护 8813 独立地址。"""
        from screenInitiative.screenInitiative import ScreenInitiative
        catalog = MagicMock()
        catalog.return_value.get_service.return_value = {
            "baseURL": "http://127.0.0.1:19813"
        }
        client = MagicMock()
        client.return_value.request_json.return_value = {"ok": True, "busy": False}
        with patch("screenInitiative.screenInitiative.ServiceCatalog", catalog), \
             patch("screenInitiative.screenInitiative.JsonHttpClient", client):
            worker = ScreenInitiative("G:/fixture", lambda _: None)
            self.assertTrue(worker.primary_idle())
        self.assertEqual(client.call_args.args[0], "http://127.0.0.1:19813")
        self.assertEqual(client.return_value.request_json.call_args.args[:2], ("GET", "/health"))


if __name__ == "__main__":
    unittest.main()
