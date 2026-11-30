"""功能：采集插件入口的测试——动作与参数转发到 CrawlerAdapter。

注册参数：无；桩替换适配器，不发起网络请求。
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pluginService.plugins.crawler.Plugin import Plugin


class CrawlerPluginTests(unittest.TestCase):
    """插件只做转发，不复制抓取逻辑。"""

    def test_handle_forwards_action_and_payload(self):
        calls = []

        class _Adapter:
            def __init__(self, root):
                self.root = root

            def handle(self, message):
                calls.append(message)
                return {"ok": True, "url": message.get("url")}

        with tempfile.TemporaryDirectory() as tmp:
            plugin = Plugin(tmp)
            with patch("microServices.CrawlerAdapter.CrawlerAdapter", _Adapter):
                receipt = plugin.handle("fetch", {"url": "https://example.test"})
        self.assertTrue(receipt["ok"])
        self.assertEqual(calls[0]["action"], "fetch")
        self.assertEqual(calls[0]["url"], "https://example.test")

    def test_capabilities(self):
        self.assertEqual(Plugin(".").capabilities(), ["crawler"])


if __name__ == "__main__":
    unittest.main()
