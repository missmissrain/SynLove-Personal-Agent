"""功能：公共 MCP、技能层及真实 HTTP 入口的隔离验收。
实现：临时插件与随机端口；不访问生产、不调用模型或真实桌面。
注册参数：无。
"""
import json
from http.client import HTTPConnection
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from kernel.transport.HttpJson import JsonHttpClient
from pluginService.service.PluginService import PluginService
from pluginService.service.PluginServiceApp import PluginServiceApp
from pluginService.service.mcp.PluginMcp import PluginMcp


class PluginMcpTests(unittest.TestCase):
    """检查发现、分发、权限边界、技能读取和实际网络接入。"""

    def setUp(self):
        """无参数；创建不会执行外部动作的测试插件。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.folder = self.root / "pluginService/plugins/demo"
        self.folder.mkdir(parents=True)
        (self.folder / "Plugin.py").write_text(
            "class Plugin:\n    def handle(self, action, payload):\n"
            "        if payload.get('text') == 'fail': raise RuntimeError('fake failure')\n"
            "        return {'echo': payload['text']}\n", encoding="utf-8")
        (self.folder / "Usage.md").write_text("# 测试用法\n只调用 demo_echo。", encoding="utf-8")
        self.manifest = {"name": "demo", "version": "1", "enabled": True, "tools": [{
            "name": "demo_echo", "action": "echo", "description": "回显",
            "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}},
                            "required": ["text"], "additionalProperties": False}}],
            "skills": [{"name": "usage", "path": "Usage.md"}]}
        self.save_manifest()
        self.app = PluginServiceApp(self.root / "pluginService")
        self.mcp = PluginMcp(self.app)

    def save_manifest(self):
        """无参数；写入当前测试清单。"""
        (self.folder / "plugin.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def request(self, method, params=None):
        """method/params 为协议输入；走公共协议层。"""
        return self.mcp.handle({"jsonrpc": "2.0", "id": 8, "method": method, "params": params or {}})

    def test_discovery_does_not_load_plugin_and_skill_is_readable(self):
        """无参数；只发现不 import，技能读取得到原文而非路径。"""
        self.assertEqual(self.request("tools/list")["result"]["tools"][0]["name"], "demo_echo")
        self.assertEqual(self.app._loaded, {})
        uri = self.request("resources/list")["result"]["resources"][0]["uri"]
        self.assertEqual(uri, "skill://demo/usage")
        self.assertIn("测试用法", self.request("resources/read", {"uri": uri})["result"]["contents"][0]["text"])

    def test_call_validation_and_execution_error(self):
        """无参数；参数错误不执行，业务失败返回 isError，成功保留结构化文本。"""
        self.assertEqual(self.request("tools/call", {"name": "demo_echo", "arguments": {"text": 1}})["error"]["code"], -32602)
        self.assertEqual(self.app._loaded, {})
        self.assertTrue(self.request("tools/call", {"name": "demo_echo", "arguments": {"text": "fail"}})["result"]["isError"])
        reply = self.request("tools/call", {"name": "demo_echo", "arguments": {"text": "hello"}})
        self.assertEqual(json.loads(reply["result"]["content"][0]["text"]), {"echo": "hello"})

    def test_disabled_plugin_hidden_and_not_callable(self):
        """无参数；禁用后工具与技能消失，已有实例也不能绕过。"""
        self.manifest["enabled"] = False
        self.save_manifest()
        self.assertEqual(self.request("tools/list")["result"]["tools"], [])
        self.assertEqual(self.request("resources/list")["result"]["resources"], [])
        self.assertIn("error", self.request("tools/call", {"name": "demo_echo"}))

    def test_skill_escape_and_undeclared_resource_rejected(self):
        """无参数；技能不能读取清单外资源或插件外的文件。"""
        self.assertIn("error", self.request("resources/read", {"uri": "file:///outside"}))
        (self.folder.parent / "Secret.md").write_text("private", encoding="utf-8")
        self.manifest["skills"][0]["path"] = "../Secret.md"
        self.save_manifest()
        result = self.request("resources/read", {"uri": "skill://demo/usage"})
        self.assertIn("error", result)
        self.assertNotIn("private", json.dumps(result))

    def test_duplicate_tool_and_invalid_protocol(self):
        """无参数；重复工具名、非法方法和通知不会意外执行插件。"""
        self.manifest["tools"].append(dict(self.manifest["tools"][0]))
        self.save_manifest()
        self.assertIn("error", self.request("tools/list"))
        self.assertEqual(self.request("missing")["error"]["code"], -32601)
        self.assertEqual(self.mcp.handle([])["error"]["code"], -32600)
        self.assertIsNone(self.mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(self.app._loaded, {})

    def test_crawler_scope_uses_shared_mcp(self):
        """无参数；规范插件保留抓取工具名和调用 id，禁止跨插件。"""
        app = PluginServiceApp(Path(__file__).resolve().parents[1] / "pluginService")
        mcp = PluginMcp(app)
        def call(key, method, params):
            """key 为请求 id，method/params 为 MCP 方法及参数；限定 crawler 插件。"""
            return mcp.handle({"jsonrpc": "2.0", "id": key, "method": method,
                               "params": params}, allowed_plugin="crawler")
        with patch("kernel.transport.HttpText.HttpText.get", return_value="<p>原文</p>"):
            reply = call(5, "tools/call", {"name": "crawler_fetch",
                                           "arguments": {"url": "https://example.com"}})
        self.assertEqual(reply["id"], 5)
        self.assertEqual(reply["result"]["content"][0]["text"], "<p>原文</p>")
        reply = call(6, "tools/call", {"name": "windows_call",
                                         "arguments": {"tool": "anything"}})
        self.assertIn("error", reply)
        reply = call(7, "resources/read", {"uri": "skill://windows/usage"})
        self.assertIn("error", reply)

    def test_native_result_and_invalid_manifest(self):
        """无参数；原生结果保留错误标记，错误清单类型不能静默变为空数组。"""
        self.manifest["tools"][0]["resultMode"] = "mcp"
        self.save_manifest()
        native = {"content": [{"type": "text", "text": "操作失败"}], "isError": True}
        with patch.object(self.app, "invoke", return_value=native):
            result = self.request("tools/call", {"name": "demo_echo", "arguments": {"text": "x"}})
        self.assertEqual(result["result"], native)
        self.manifest["skills"] = {}
        self.save_manifest()
        self.assertIn("error", self.request("resources/list"))

    def test_legacy_config_maps_to_single_crawler_implementation(self):
        """无参数；旧配置的别名与公共 MCP 共用同一实例和配置。"""
        svc = self.root / "pluginService"
        folder = svc / "plugins/crawler"
        folder.mkdir()
        source = Path(__file__).resolve().parents[1] / "pluginService/plugins/crawler"
        for name in ("Plugin.py", "plugin.json"):
            (folder / name).write_bytes((source / name).read_bytes())
        app = PluginServiceApp(svc, settings={"plugins": [{
            "name": "crawl", "module": "plugins.crawl.CrawlPlugin", "class": "CrawlPlugin",
            "config": {"rsshub": "http://localhost:1201"}}]})
        plugin = app.plugin("crawler")
        self.assertIs(plugin, app.plugin("crawler"))
        self.assertEqual(plugin.rsshub, "http://localhost:1201")
        path = folder / "plugin.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**manifest, "enabled": False}), encoding="utf-8")
        tools = PluginMcp(app).handle({"jsonrpc": "2.0", "id": 1,
                                       "method": "tools/list"})["result"]["tools"]
        self.assertNotIn("crawler_feed", {row["name"] for row in tools})
        with self.assertRaises(ValueError):
            app.plugin("crawler")

    def test_real_manifests_share_one_tool_and_skill_catalog(self):
        """无参数；发现实际插件和技能，确认登记无重复且发现阶段不加载业务实现。"""
        app = PluginServiceApp(Path(__file__).resolve().parents[1] / "pluginService", settings={})
        mcp = PluginMcp(app)
        self.assertEqual({entry.name for entry in app.loader.enabled()},
                         {"coding", "crawler", "memory", "music", "news", "reminders", "video", "weather", "windows"})
        registrations = mcp.registrations()
        self.assertEqual({row[0] for row in registrations.values()},
                         {entry.name for entry in app.loader.enabled()})
        self.assertTrue(mcp.skills.catalog())
        self.assertEqual(app._loaded, {})

    def test_remote_listener_requires_authentication_design(self):
        """无参数；新增桌面工具入口不能意外向公网开放。"""
        with self.assertRaises(ValueError):
            PluginService(self.root, host="0.0.0.0")

    def test_http_initialize_discovery_call_and_skill(self):
        """无参数；随机端口启动真实服务，验证公共入口完整调用链后回收线程。"""
        service = PluginService(self.root, port=0)
        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            limit = time.monotonic() + 5
            while service.server is None and thread.is_alive() and time.monotonic() < limit:
                time.sleep(.01)
            self.assertIsNotNone(service.server)
            client = JsonHttpClient("http://127.0.0.1:%s" % service.server.server_port)
            def send(method, params=None):
                """method/params 为测试请求；通过真实 HTTP 发送。"""
                return client.request_json("POST", "/mcp", {"jsonrpc": "2.0", "id": 1,
                                                       "method": method, "params": params or {}})
            self.assertEqual(send("initialize")["result"]["serverInfo"]["name"], "synlove-plugins")
            self.assertEqual(send("tools/list")["result"]["tools"][0]["name"], "demo_echo")
            self.assertIn("result", send("tools/call", {"name": "demo_echo", "arguments": {"text": "http"}}))
            self.assertIn("测试用法", send("resources/read", {"uri": "skill://demo/usage"})["result"]["contents"][0]["text"])
            conn = HTTPConnection("127.0.0.1", service.server.server_port, timeout=5)
            try:
                conn.request("GET", "/v1/plugins")
                response = conn.getresponse()
                self.assertEqual(response.status, 404)
                response.read()
            finally:
                conn.close()
            conn = HTTPConnection("127.0.0.1", service.server.server_port, timeout=5)
            try:
                conn.request("POST", "/mcp", json.dumps({
                    "jsonrpc": "2.0", "method": "notifications/initialized"}))
                response = conn.getresponse()
                self.assertEqual(response.status, 202)
                self.assertEqual(response.read(), b"")
            finally:
                conn.close()
        finally:
            if service.server:
                service.server.shutdown()
                service.server.server_close()
            thread.join(5)
            self.assertFalse(thread.is_alive())
