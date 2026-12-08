"""功能：验证管理 tick 入口从 ServiceCatalog 读取微信管理地址。

实现：注入目录与 HTTP 客户端替身，检查管理路径和请求基地址。
注册参数：无；测试方法使用模块内替身。
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class RunAdminTickCatalogTests(unittest.TestCase):
    """管理 tick 的服务目录边界回归。"""

    def test_main_uses_catalog_url(self):
        """验证管理 tick 不使用独立注入口端口。"""
        from tools import RunAdminTick
        catalog = type("Catalog", (), {
            "__init__": lambda self, **kwargs: None,
            "get_service": lambda self, name: {
                "weixinAdminURL": "http://127.0.0.1:19081"
            }
        })
        client = MagicMock()
        client.return_value.request_json.return_value = {"ok": True}
        with patch.object(RunAdminTick, "ServiceCatalog", catalog), \
             patch.object(RunAdminTick, "JsonHttpClient", client), \
             patch.object(sys, "argv", ["RunAdminTick", "--action", "memory-tick"]):
            self.assertEqual(RunAdminTick.main(), 0)
        self.assertEqual(client.call_args.args[0], "http://127.0.0.1:19081")
        self.assertEqual(client.return_value.request_json.call_args.args[:2],
                         ("POST", "/admin/memory-tick"))


if __name__ == "__main__":
    unittest.main()
