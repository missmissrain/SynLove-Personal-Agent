"""功能：验证 Harness Web 与注入口端口读取服务目录。

实现：构造临时 ServiceCatalog 替身，覆盖重启和控制台看护的动态端口。
注册参数：无；测试方法使用目录替身。
"""

import unittest
from unittest.mock import MagicMock, patch


class HarnessPortCatalogTests(unittest.TestCase):
    """Core 运行端口目录边界回归。"""

    def test_restart_stack_reads_core_and_channels(self):
        """验证重启脚本读取两个目录项。"""
        from tools import RestartStack
        catalog = MagicMock()
        catalog.return_value.get_service.side_effect = lambda name: {
            "core": {"webURL": "http://127.0.0.1:19880"},
            "channels": {"weixinAdminURL": "http://127.0.0.1:19881"},
        }[name]
        with patch.object(RestartStack, "ServiceCatalog", catalog):
            self.assertEqual(RestartStack.backend_ports(), (19880, 19881))

    def test_console_watch_reads_core_and_channels(self):
        """验证控制台看护脚本读取两个目录项。"""
        from tools import consoleWatch
        catalog = MagicMock()
        catalog.return_value.get_service.side_effect = lambda name: {
            "core": {"webURL": "http://127.0.0.1:19882"},
            "channels": {"weixinAdminURL": "http://127.0.0.1:19883"},
        }[name]
        with patch.object(consoleWatch, "ServiceCatalog", catalog):
            self.assertEqual(consoleWatch.backend_ports(), (19882, 19883))


if __name__ == "__main__":
    unittest.main()
