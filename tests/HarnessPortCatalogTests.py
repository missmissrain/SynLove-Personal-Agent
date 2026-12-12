"""功能：验证 Harness Web 与注入口端口读取服务目录。

实现：构造临时 ServiceCatalog 替身，覆盖重启和控制台看护的动态端口。
注册参数：无；测试方法使用目录替身。
"""

import os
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
        with patch.object(RestartStack, "ServiceCatalog", catalog), patch.dict(
                os.environ, {"DSH_HARNESS_PORT": "", "DSH_WEIXIN_INJECT_PORT": ""}):
            self.assertEqual(RestartStack.backend_ports(), (19880, 19881))

    def test_console_watch_reads_console_identity(self):
        """验证控制台窗口看护只认可目录登记服务的身份回执。"""
        from tools import consoleWatch
        catalog = MagicMock()
        catalog.return_value.health_url.return_value = "http://127.0.0.1:19882/health"
        client = MagicMock()
        client.return_value.request_json.return_value = {"ok": True, "service": "console"}
        with patch.object(consoleWatch, "ServiceCatalog", catalog), patch.object(
                consoleWatch, "JsonHttpClient", client):
            self.assertTrue(consoleWatch.console_ready())
            catalog.return_value.health_url.assert_called_once_with("console")
            client.return_value.request_json.return_value = {"ok": True, "service": "other"}
            self.assertFalse(consoleWatch.console_ready())


if __name__ == "__main__":
    unittest.main()
