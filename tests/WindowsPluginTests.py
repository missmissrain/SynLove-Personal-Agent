"""功能：验证迁移后的 Windows 插件、配置与公共 MCP 调用。
实现：临时项目与假通讯客户端；不连接桌面、不执行鼠标键盘。
注册参数：无。
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from pluginService.plugins.windows.Plugin import Plugin
from pluginService.plugins.windows.WindowsDesktopService import WindowsDesktopService
from pluginService.service.PluginServiceApp import PluginServiceApp
from pluginService.service.mcp.PluginMcp import PluginMcp


class WindowsPluginTests(unittest.TestCase):
    """检查唯一实现的配置、发现、调用与失败语义。"""

    def setUp(self):
        """无参数；创建临时项目根，避免读取生产凭据。"""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        config = self.root / "config"
        config.mkdir()
        (config / "serviceConfig.json").write_text(json.dumps({
            "version": 1,
            "services": {"windows": {"baseURL": "http://127.0.0.1:17865",
                                       "management": "external", "timeoutSeconds": 120}},
        }), encoding="utf-8")

    def test_config_and_lazy_client(self):
        """无参数；保留配置文件与覆盖参数，实例构造不连接桌面。"""
        folder = self.root / "config"
        folder.mkdir(exist_ok=True)
        (folder / "windowsMcpConfig.json").write_text(json.dumps({
            "url": "http://127.0.0.1:19999/mcp", "token": "fake",
            "toolCallTimeoutMs": 3500}), encoding="utf-8")
        plugin = Plugin(self.root, {"toolCallTimeoutMs": 9000})
        self.assertEqual(plugin.url, "http://127.0.0.1:19999/mcp")
        self.assertEqual((plugin.token, plugin.timeout, plugin.client), ("fake", 9, None))

    def test_plugin_owns_desktop_address_and_credential_validation(self):
        """无参数；桌面私有地址与凭据只由 windows 插件验证。"""
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            Plugin(self.root, {"url": "http://example.com/mcp"})
        with self.assertRaisesRegex(ValueError, "凭据"):
            Plugin(self.root, {"enabled": True, "token": "short"})
        with self.assertRaisesRegex(ValueError, "超时"):
            Plugin(self.root, {"toolCallTimeoutMs": 0})
        valid = Plugin(self.root, {"enabled": True, "token": "x" * 40,
                                   "url": "https://example.com/mcp"})
        self.assertEqual(valid.url, "https://example.com/mcp")

    def test_discover_and_call_keep_payload_and_result(self):
        """无参数；只透传已选工具参数，保留原生内容与错误标记。"""
        plugin = Plugin(self.root, {"token": "fake"})
        native = {"content": [{"type": "text", "text": "失败"}], "isError": True}
        with patch("pluginService.plugins.windows.Plugin.McpHttpClient") as factory:
            factory.return_value.tools.return_value = [{"name": "screen"}]
            factory.return_value.call_tool.return_value = native
            self.assertEqual(plugin.handle("tools", {}), [{"name": "screen"}])
            self.assertEqual(plugin.handle("call", {"tool": "screen", "arguments": {"x": 4}}), native)
            factory.assert_called_once_with(plugin.url, token="fake", timeout=120)
            factory.return_value.call_tool.assert_called_once_with("screen", {"x": 4})

    def test_invalid_action_does_not_connect(self):
        """无参数；未知动作不初始化客户端，网络错误显式抛出。"""
        plugin = Plugin(self.root)
        with patch("pluginService.plugins.windows.Plugin.McpHttpClient") as factory:
            with self.assertRaises(KeyError):
                plugin.handle("list_windows", {})
            factory.assert_not_called()
            factory.return_value.tools.side_effect = RuntimeError("offline")
            with self.assertRaisesRegex(RuntimeError, "offline"):
                plugin.handle("tools", {})

    def test_legacy_configuration_uses_new_implementation(self):
        """无参数；旧注册配置定位新源码，兼容动作复用同一实现。"""
        source = Path(__file__).resolve().parents[1] / "pluginService/plugins/windows"
        folder = self.root / "pluginService/plugins/windows"
        folder.mkdir(parents=True)
        for name in ("Plugin.py", "plugin.json"):
            (folder / name).write_bytes((source / name).read_bytes())
        app = PluginServiceApp(self.root / "pluginService", settings={"plugins": [{
            "name": "windows", "module": "plugins.windows.WindowsPlugin",
            "class": "WindowsPlugin", "config": {"token": "fake"}}]})
        plugin = app.plugin("windows")
        self.assertEqual(plugin.token, "fake")
        names = [row["name"] for row in PluginMcp(app).handle({"jsonrpc": "2.0", "id": 1,
                                          "method": "tools/list"})["result"]["tools"]]
        self.assertEqual(names, ["windows_tools", "windows_call"])

    def test_public_mcp_loads_with_injected_root(self):
        """无参数；实际加载器注入临时项目根，MCP 保留原生错误和离线错误。"""
        source = Path(__file__).resolve().parents[1] / "pluginService/plugins/windows"
        folder = self.root / "pluginService/plugins/windows"
        folder.mkdir(parents=True)
        for name in ("Plugin.py", "plugin.json"):
            (folder / name).write_bytes((source / name).read_bytes())
        app = PluginServiceApp(self.root / "pluginService")
        mcp = PluginMcp(app)
        request = {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                   "params": {"name": "windows_call", "arguments": {
                       "tool": "screen", "arguments": {"x": 1}}}}
        native = {"content": [{"type": "text", "text": "工具失败"}], "isError": True}
        with patch("kernel.transport.McpHttpClient.McpHttpClient") as factory:
            factory.return_value.call_tool.return_value = native
            result = mcp.handle(request)
            self.assertEqual(result["result"], native)
            self.assertEqual(app._loaded["windows"].root, self.root.resolve())
            factory.return_value.call_tool.side_effect = RuntimeError("offline")
            self.assertTrue(mcp.handle(request)["result"]["isError"])

    def test_capabilities(self):
        """无参数；保留 Windows 插件能力标识。"""
        self.assertEqual(Plugin(self.root).capabilities(), ["windows"])

    def test_desktop_runtime_uses_process_manager(self):
        """配置有效时由统一进程层启动桌面 MCP，不直接创建 subprocess。"""
        folder = self.root / "config"
        folder.mkdir(exist_ok=True)
        python = self.root / "python.exe"
        python.write_bytes(b"fixture")
        (folder / "windowsMcpConfig.json").write_text(json.dumps({
            "enabled": True, "url": "http://127.0.0.1:17865/mcp",
            "token": "x" * 32, "python": str(python)}), encoding="utf-8")
        with patch("pluginService.plugins.windows.WindowsDesktopService.ProcessManager") as manager:
            manager.return_value.spawn.return_value.wait.return_value = 0
            self.assertEqual(WindowsDesktopService(self.root).run_service(), 0)
            spec = manager.return_value.spawn.call_args.args[0]
            self.assertEqual(spec.name, "windows-mcp")
            self.assertEqual(spec.command[-4:-2], ["--host", "127.0.0.1"])

    def test_desktop_runtime_requires_explicit_port(self):
        """无参数；桌面服务缺少端口时不得回退到内置监听端口。"""
        folder = self.root / "config"
        folder.mkdir(exist_ok=True)
        (folder / "windowsMcpConfig.json").write_text(json.dumps({
            "enabled": True, "url": "http://127.0.0.1/mcp", "token": "x" * 32,
            "python": str(self.root / "python.exe")}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "回环HTTP"):
            WindowsDesktopService(self.root).run_service()
