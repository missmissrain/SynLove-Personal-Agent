"""功能：验证 Windows 插件默认 MCP 地址来自 ServiceCatalog。

实现：使用临时服务目录构造插件，不连接桌面服务。
注册参数：无。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pluginService.plugins.windows.Plugin import Plugin


class WindowsCatalogTests(unittest.TestCase):
    """Windows MCP 地址登记回归测试。"""

    def test_default_url_uses_windows_service(self):
        """验证未提供显式 URL 时使用目录地址并补 MCP 路径。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "config"
            config.mkdir()
            (config / "serviceConfig.json").write_text(json.dumps({
                "version": 1,
                "services": {"windows": {"baseURL": "http://127.0.0.1:19065",
                                           "management": "external", "timeoutSeconds": 120}},
            }), encoding="utf-8")
            with patch.dict(os.environ, {"SYNLOVE_WINDOWS_BASE_URL": "",
                                              "SYNLOVE_SERVICE_CONFIG": str(config / "serviceConfig.json")}):
                self.assertEqual(Plugin(root).url, "http://127.0.0.1:19065/mcp")


if __name__ == "__main__":
    unittest.main()
