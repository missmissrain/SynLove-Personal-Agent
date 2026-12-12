"""功能：验证停止栈端口清理读取 Core 与 Channels 服务目录。

实现：注入目录替身，检查默认端口集合和显式端口参数兼容。
注册参数：无；测试方法使用目录替身。
"""

import os
import unittest
from unittest.mock import MagicMock, patch


class StopStackCatalogTests(unittest.TestCase):
    """停止栈服务目录边界回归。"""

    def test_backend_ports_come_from_catalog(self):
        """验证停止栈默认端口来自目录。"""
        from tools import stop_stack
        catalog = MagicMock()
        catalog.return_value.get_service.side_effect = lambda name: {
            "core": {"webURL": "http://127.0.0.1:19990"},
            "channels": {"weixinAdminURL": "http://127.0.0.1:19991"},
        }[name]
        with patch.object(stop_stack, "ServiceCatalog", catalog), patch.dict(
                os.environ, {"DSH_HARNESS_PORT": "", "DSH_WEIXIN_INJECT_PORT": ""}):
            self.assertEqual(stop_stack.backend_ports(), (19990, 19991))


if __name__ == "__main__":
    unittest.main()
