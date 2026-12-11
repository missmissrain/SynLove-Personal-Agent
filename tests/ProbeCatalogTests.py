"""功能：验证能力探针从 ServiceCatalog 读取服务地址。

实现：注入目录替身与 HTTP 探针，覆盖插件、主动行动和 Channels 三类地址。
注册参数：无；测试方法使用内存替身。
"""

import unittest
from unittest.mock import MagicMock, patch


class ProbeCatalogTests(unittest.TestCase):
    """能力探针服务目录边界回归。"""

    def setUp(self):
        """无参数；创建目录和 HTTP 替身。"""
        self.catalog = MagicMock()
        self.catalog.return_value.get_service.side_effect = lambda name: {
            "plugins": {"baseURL": "http://127.0.0.1:19830"},
            "proactive": {"baseURL": "http://127.0.0.1:19820/v1"},
            "channels": {"baseURL": "http://127.0.0.1:19805/v1"},
        }[name]
        self.http = MagicMock()
        self.http.get_json.return_value = (200, {"value": {"jobs": []}}, None)
        self.http.post_json.side_effect = [
            (200, {"result": {"tools": [{"name": "music_status"}]}}, None),
            (200, {"result": {"content": [{"text": '{"playing": false, "paused": false, "queue": [], "target": null, "position": 0}'}]}}, None)]

    def test_probe_bases_come_from_catalog(self):
        """验证三类探针请求使用目录地址。"""
        from verification.Probes.AutomationProbe import AutomationProbe
        from verification.Probes.GatewayProbe import GatewayProbe
        from verification.Probes.PluginProbe import PluginProbe
        with patch("verification.Probes.AutomationProbe.ServiceCatalog", self.catalog), \
             patch("verification.Probes.GatewayProbe.ServiceCatalog", self.catalog), \
             patch("verification.Probes.PluginProbe.ServiceCatalog", self.catalog):
            PluginProbe("G:/fixture", self.http, {}).run()
            AutomationProbe("G:/fixture", self.http, {})._jobs()
            GatewayProbe("G:/fixture", self.http, {}).run()
        urls = [call.args[0] for call in self.http.get_json.call_args_list]
        posts = [call.args[0] for call in self.http.post_json.call_args_list]
        self.assertEqual(posts, ["http://127.0.0.1:19830/mcp"] * 2)
        self.assertIn("http://127.0.0.1:19820/v1/status", urls)
        self.assertIn("http://127.0.0.1:19805/v1/status", urls)


if __name__ == "__main__":
    unittest.main()
