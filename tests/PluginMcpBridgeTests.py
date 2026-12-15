"""功能：验证 Harness 到统一插件 MCP 的 stdio 桥接白名单与兼容别名。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class PluginMcpBridgeTests(unittest.TestCase):
    """固定插件只调用统一 MCP 客户端，不加载旧业务 Worker。"""

    def _bridge(self, name="digest"):
        """无参数；建立带最小插件清单的隔离桥接器。"""
        folder = tempfile.TemporaryDirectory()
        root = Path(folder.name)
        plugin = root / "pluginService" / "plugins" / "news"
        plugin.mkdir(parents=True)
        (plugin / "plugin.json").write_text(json.dumps({
            "name": "news", "version": "1", "entry": "Plugin.py",
            "tools": [{"name": "news_schedule"}, {"name": "news_run"}]
        }), encoding="utf-8")
        (plugin / "Plugin.py").write_text("class Plugin: pass", encoding="utf-8")
        catalog = Mock()
        catalog.get_service.return_value = {"baseURL": "http://127.0.0.1:8830",
                                            "timeoutSeconds": 2}
        client = Mock()
        client.tools.return_value = [{"name": "news_schedule"}, {"name": "news_run"},
                                     {"name": "other"}]
        patcher = patch.multiple(
            "pluginService.service.PluginMcpBridge",
            ServiceCatalog=Mock(return_value=catalog),
            McpHttpClient=Mock(return_value=client))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(folder.cleanup)
        from pluginService.service.PluginMcpBridge import PluginMcpBridge
        return PluginMcpBridge(name, root), client

    def test_initialize_advertises_tools_and_notifications_have_no_reply(self):
        """无参数；验证标准客户端可发现工具，通知不会产生额外响应。"""
        bridge, _ = self._bridge()
        init = bridge.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(init["result"]["capabilities"], {"tools": {}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "news")
        self.assertIsNone(bridge.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))

    def test_tools_are_filtered_and_legacy_digest_aliases_are_exported(self):
        """无参数；只导出当前插件工具，并将 digest 旧名称映射到 news。"""
        bridge, _ = self._bridge()
        result = bridge.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual([item["name"] for item in result["result"]["tools"]],
                         ["digest_schedule", "digest_run"])

    def test_call_uses_canonical_tool_and_rejects_other_plugin(self):
        """name/arguments 为 MCP 调用；验证别名和插件边界。"""
        bridge, client = self._bridge()
        client.call_tool.return_value = {"content": [{"type": "text", "text": "ok"}]}
        result = bridge.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                "params": {"name": "digest_run", "arguments": {"dry_run": True}}})
        self.assertEqual(result["result"]["content"][0]["text"], "ok")
        client.call_tool.assert_called_once_with("news_run", {"dry_run": True})
        denied = bridge.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                "params": {"name": "other", "arguments": {}}})
        self.assertEqual(denied["error"]["code"], -32602)


if __name__ == "__main__":
    unittest.main()
