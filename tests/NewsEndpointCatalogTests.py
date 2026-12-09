"""功能：验证新闻运行入口只使用 ServiceCatalog 注入的 RSSHub 地址。

实现：检查规范化地址和缺失登记的显式失败，不启动采集、模型或通知。
注册参数：无。
"""

import unittest

from pluginService.plugins.news.RunDigest import configured_rsshub


class NewsEndpointCatalogTests(unittest.TestCase):
    """新闻 RSSHub 地址回归测试。"""

    def test_catalog_address_is_required_and_normalized(self):
        """验证目录地址去除末尾斜杠后供采集器使用。"""
        self.assertEqual(configured_rsshub({"rsshubBase": "http://127.0.0.1:19100/"}),
                         "http://127.0.0.1:19100")

    def test_missing_catalog_address_fails_explicitly(self):
        """验证缺失地址不能回退到隐藏端口。"""
        with self.assertRaisesRegex(RuntimeError, "ServiceCatalog"):
            configured_rsshub({})


if __name__ == "__main__":
    unittest.main()
