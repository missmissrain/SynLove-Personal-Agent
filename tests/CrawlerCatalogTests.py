"""功能：验证 crawler 插件默认 RSSHub 地址来自 ServiceCatalog。

实现：使用临时 serviceConfig 覆盖 RSSHub 地址，不连接网络服务。
注册参数：无。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pluginService.plugins.crawler.Plugin import Plugin


class CrawlerCatalogTests(unittest.TestCase):
    """crawler RSSHub 地址回归测试。"""

    def test_default_rsshub_uses_catalog(self):
        """验证未提供插件覆盖时读取目录地址。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "config"
            config.mkdir()
            (config / "serviceConfig.json").write_text(json.dumps({
                "version": 1,
                "services": {"rsshub": {"baseURL": "http://127.0.0.1:19120",
                                          "management": "external", "timeoutSeconds": 30}},
            }), encoding="utf-8")
            with patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(config / "serviceConfig.json")}):
                self.assertEqual(Plugin(root).rsshub, "http://127.0.0.1:19120")


if __name__ == "__main__":
    unittest.main()
