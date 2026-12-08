"""功能：验证主人格桥接从 ServiceCatalog 读取 primaryAgent 地址。

实现：注入目录与 HTTP 客户端替身，覆盖默认目录地址和显式地址兼容。
注册参数：无；测试方法使用内存替身。
"""

import unittest
from unittest.mock import MagicMock, patch


class AgentBridgeCatalogTests(unittest.TestCase):
    """主人格桥接服务目录边界回归。"""

    def test_default_uses_primary_agent_catalog(self):
        """验证未提供地址时读取 primaryAgent 目录。"""
        from channels.AgentBridge import AgentBridge
        catalog = MagicMock()
        catalog.return_value.get_service.return_value = {
            "baseURL": "http://127.0.0.1:19813"
        }
        with patch("channels.AgentBridge.ServiceCatalog", catalog):
            bridge = AgentBridge(root="G:/fixture")
        self.assertEqual(bridge.base_url, "http://127.0.0.1:19813")

    def test_explicit_url_is_preserved(self):
        """验证显式地址仍可用于隔离部署。"""
        from channels.AgentBridge import AgentBridge
        bridge = AgentBridge("http://127.0.0.1:19814")
        self.assertEqual(bridge.base_url, "http://127.0.0.1:19814")


if __name__ == "__main__":
    unittest.main()
