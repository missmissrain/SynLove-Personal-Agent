"""功能：验证开机自启与链路守护读取 Core Harness 端口。

实现：注入 ServiceCatalog 替身，覆盖两个守护入口的动态端口。
注册参数：无；测试方法使用目录替身。
"""

import unittest
from unittest.mock import MagicMock, patch


class GuardPortCatalogTests(unittest.TestCase):
    """守护入口的 Core 端口目录回归。"""

    def test_autostart_reads_core_web_url(self):
        """验证开机自启读取 core.webURL。"""
        from tools import autostart
        catalog = MagicMock()
        catalog.return_value.get_service.return_value = {"webURL": "http://127.0.0.1:19980"}
        with patch.object(autostart, "ServiceCatalog", catalog):
            self.assertEqual(autostart.harness_port(), 19980)

    def test_guard_reads_core_web_url(self):
        """验证链路守护读取 core.webURL。"""
        from tools import guardService
        catalog = MagicMock()
        catalog.return_value.get_service.return_value = {"webURL": "http://127.0.0.1:19981"}
        with patch.object(guardService, "ServiceCatalog", catalog):
            self.assertEqual(guardService.harness_port(), 19981)


if __name__ == "__main__":
    unittest.main()
