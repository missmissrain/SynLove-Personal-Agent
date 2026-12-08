"""功能：验证链路恢复工具从 ServiceCatalog 获取微信注入口。

实现：注入目录替身，覆盖目录地址和显式环境变量覆盖。
注册参数：无；测试方法使用模块内替身。
"""

import os
import unittest
from unittest.mock import MagicMock, patch


class RecoverLinksCatalogTests(unittest.TestCase):
    """链路恢复入口的服务目录边界回归。"""

    def test_catalog_base_and_port(self):
        """验证默认地址与端口来自 Channels 目录。"""
        from tools import recoverLinks
        catalog = MagicMock()
        catalog.return_value.get_service.return_value = {
            "weixinAdminURL": "http://127.0.0.1:19081"
        }
        with patch.object(recoverLinks, "ServiceCatalog", catalog), \
             patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DSH_WEIXIN_INJECT_PORT", None)
            self.assertEqual(recoverLinks.inject_base(), "http://127.0.0.1:19081")
            self.assertEqual(recoverLinks.inject_port(), 19081)

    def test_environment_port_is_explicit_override(self):
        """验证隔离回归的显式端口覆盖目录。"""
        from tools import recoverLinks
        with patch.dict(os.environ, {"DSH_WEIXIN_INJECT_PORT": "19082"}):
            self.assertEqual(recoverLinks.inject_base(), "http://127.0.0.1:19082")
            self.assertEqual(recoverLinks.inject_port(), 19082)

    def test_harness_port_uses_core_catalog(self):
        """验证链路恢复等待 Harness 使用 core.webURL。"""
        from tools import recoverLinks
        catalog = MagicMock()
        catalog.return_value.get_service.return_value = {
            "webURL": "http://127.0.0.1:19083"
        }
        with patch.object(recoverLinks, "ServiceCatalog", catalog), \
             patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DSH_HARNESS_PORT", None)
            self.assertEqual(recoverLinks.harness_port(), 19083)


if __name__ == "__main__":
    unittest.main()
