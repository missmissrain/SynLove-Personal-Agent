"""功能：验证开机自启与链路守护读取 Core Harness 端口。

实现：注入 ServiceCatalog 替身，覆盖两个守护入口的动态端口。
注册参数：无；测试方法使用目录替身。
"""

import unittest
import tempfile
from pathlib import Path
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

    def test_guard_catalog_uses_project_config(self):
        """验证守护器服务目录读取当前项目配置文件。"""
        from tools import guardService
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(guardService, "ROOT", root), \
                    patch("kernel.registry.ServiceCatalog.ServiceCatalog") as catalog:
                guardService.service_catalog()
                catalog.assert_called_once_with(root=root)


if __name__ == "__main__":
    unittest.main()
