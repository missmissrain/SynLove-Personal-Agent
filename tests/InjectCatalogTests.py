"""功能：验证调试注入 CLI 默认使用 Channels 服务目录。

实现：替换目录和 HTTP 客户端，覆盖默认目录地址与显式端口覆盖。
注册参数：无；测试方法通过 argv 注入参数。
"""

import unittest
from unittest.mock import MagicMock, patch


class InjectCatalogTests(unittest.TestCase):
    """调试注入入口的目录边界回归。"""

    def test_default_uses_catalog(self):
        """验证未指定端口时使用 Channels 目录。"""
        from tools import inject
        catalog = MagicMock()
        catalog.return_value.get_service.return_value = {
            "weixinAdminURL": "http://127.0.0.1:19081"
        }
        client = MagicMock()
        client.return_value.request_json.return_value = {"ok": True}
        with patch.object(inject, "ServiceCatalog", catalog), \
             patch.object(inject, "JsonHttpClient", client):
            self.assertEqual(inject.main(["你好"]), 0)
        self.assertEqual(client.call_args.args[0], "http://127.0.0.1:19081")

    def test_explicit_port_is_override(self):
        """验证隔离回归显式端口仍可用。"""
        from tools import inject
        client = MagicMock()
        client.return_value.request_json.return_value = {"ok": True}
        with patch.object(inject, "JsonHttpClient", client):
            self.assertEqual(inject.main(["你好", "--port", "19082"]), 0)
        self.assertEqual(client.call_args.args[0], "http://127.0.0.1:19082")


if __name__ == "__main__":
    unittest.main()
