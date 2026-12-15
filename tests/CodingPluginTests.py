"""功能：离线验证编码插件真实分发、权限、命令、环境和失败传播。
实现：临时配置与假进程管理器；不调用实际编码模型。注册参数：无。
"""
import json
import os
import subprocess
import tempfile
import unittest
import threading
from functools import partial
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from kernel.process.ProcessManager import ProcessManager
from kernel.registry.ServiceCatalog import ServiceCatalog
from pluginService.plugins.coding.CodexExecutor import CodexExecutor
from pluginService.plugins.coding.Plugin import Plugin
from pluginService.service.PluginHttpHandler import PluginHttpHandler
from pluginService.service.PluginServiceApp import PluginServiceApp
from pluginService.service.mcp.PluginMcp import PluginMcp


class CodingPluginTests(unittest.TestCase):
    """共享执行器与公共 MCP 的行为验收。"""

    def call_coding(self, message):
        """message 为 MCP 请求；通过插件服务唯一装配入口调用编码工具。"""
        return PluginMcp(PluginServiceApp(Path(__file__).resolve().parents[1] / "pluginService")).handle(
            {"jsonrpc": "2.0", **message}, allowed_plugin="coding")

    def setUp(self):
        """无参数；临时根目录与进程结果，避免修改运行配置。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        config = self.root / "config"
        config.mkdir()
        (config / "serviceConfig.json").write_text(json.dumps({
            "version": 1, "services": {"opencode": {
                "baseURL": "http://127.0.0.1:4096", "management": "external",
                "timeoutSeconds": 60}}}), encoding="utf-8")
        catalog_env = patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(config / "serviceConfig.json")})
        catalog_env.start()
        self.addCleanup(catalog_env.stop)
        self.manager = Mock()
        self.manager.run.return_value = SimpleNamespace(stdout=b"done", stderr=b"", returncode=0)
        self.executor = CodexExecutor(self.root, manager=self.manager)
        self.executor.config = {"allowRun": True, "binaries": {"codex": "codex.exe", "opencode": "opencode.exe"},
                                "workspaces": {"test": str(self.root)}}

    def test_discovery_and_worker_invoke_common_executor(self):
        """无参数；旧工具名保留，Worker 实际调用公共插件而非旧适配器。"""
        names = self.call_coding({"id": 1, "method": "tools/list"})["result"]["tools"]
        self.assertEqual({row["name"] for row in names},
                         {"server_codex", "server_opencode", "coding_dispatch"})
        with patch.object(CodexExecutor, "execute", return_value={"content": [], "isError": False}) as call:
            value = self.call_coding({"id": 2, "method": "tools/call", "params": {
                "name": "server_codex", "arguments": {"action": "run", "workspace": "test", "prompt": "测试"}}})
        call.assert_called_once_with("codex", {"action": "run", "workspace": "test", "prompt": "测试"})
        self.assertFalse(value["result"]["isError"])

    def test_http_readiness_uses_configured_executor(self):
        """无参数。回环 HTTP 验证固定版本命令与失败状态。"""
        app = Mock()
        app.plugin.return_value = Plugin(self.root, executor=self.executor)
        handler = partial(PluginHttpHandler, service=SimpleNamespace(app=app))
        with HTTPServer(("127.0.0.1", 0), handler) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                for version, status in ((b"codex-cli 1", 200), (b"invalid", 503)):
                    self.manager.run.return_value.stdout = version
                    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                    try:
                        conn.request("GET", "/health/coding")
                        reply = conn.getresponse()
                        self.assertEqual(reply.status, status)
                        self.assertEqual(json.load(reply)["plugin"], "coding")
                    finally:
                        conn.close()
            finally:
                server.shutdown()
                worker.join()
        self.assertEqual(self.manager.run.call_args.args[0], ["codex.exe", "--version"])

    def test_command_environment_and_output_limit(self):
        """无参数；精确参数、安全沙盒、密钥过滤和返回截断保持兼容。"""
        self.manager.run.return_value.stdout = ("甲" * 21000).encode()
        with patch.dict(os.environ, {"MODEL_TOKEN": "private", "TASK_VISIBLE": "yes"}):
            value = self.executor.execute("codex", {"action": "run", "workspace": "test", "prompt": " 修复 "})
        args, options = self.manager.run.call_args
        self.assertEqual(args[0], ["codex.exe", "exec", "--skip-git-repo-check", "--json",
                                   "-s", "workspace-write", "修复"])
        self.assertEqual(options["cwd"], str(self.root))
        self.assertEqual(options["timeout"], 1700)
        self.assertNotIn("MODEL_TOKEN", options["env"])
        self.assertEqual(options["env"]["TASK_VISIBLE"], "yes")
        self.assertEqual(len(value["content"][0]["text"]), 20000)

    def test_denied_inputs_never_start_process(self):
        """无参数；关闭执行、越界工作区、空提示、未支持操作及续会话全部拒绝。"""
        cases = [("codex", {"action": "stats"}), ("other", {"action": "run"}),
                 ("codex", {"action": "run", "workspace": "outside", "prompt": "x"}),
                 ("codex", {"action": "run", "workspace": "test", "prompt": " "}),
                 ("codex", {"action": "run", "workspace": "test", "prompt": "x", "sessionId": "old"})]
        for engine, args in cases:
            with self.subTest(engine=engine, args=args), self.assertRaises(ValueError):
                self.executor.execute(engine, args)
        self.executor.config["allowRun"] = False
        with self.assertRaises(ValueError):
            self.executor.execute("opencode", {"action": "run", "workspace": "test", "prompt": "x"})
        self.manager.run.assert_not_called()

    def test_opencode_queries_and_fork(self):
        """无参数；已有会话必须先在指定工作区核对，再 attach 服务并 fork。"""
        self.manager.run.side_effect = [SimpleNamespace(stdout=b"old\n", stderr=b"", returncode=0),
                                        SimpleNamespace(stdout=b"done", stderr=b"", returncode=0)]
        with patch("pluginService.plugins.coding.OpenCodeCommand.OpenCodeCommand.major_version", return_value=1):
            self.executor.execute("opencode", {"action": "run", "workspace": "test", "prompt": "x", "sessionId": "old"})
        self.assertEqual(self.manager.run.call_args.args[0],
                         ["opencode.exe", "run", "--auto", "--attach",
                          ServiceCatalog(root=self.root).get_service("opencode")["baseURL"],
                          "--dir", str(self.root), "--fork", "-s", "old", "x"])
        self.manager.run.side_effect = None
        self.executor.config["allowRun"] = False
        with patch("pluginService.plugins.coding.OpenCodeCommand.OpenCodeCommand.major_version", return_value=1):
            for action, suffix in (("stats", ["stats"]), ("list_sessions", ["session", "list"])):
                self.executor.execute("opencode", {"action": action})
                self.assertEqual(self.manager.run.call_args.args[0], ["opencode.exe"] + suffix)

    def test_codex_zero_exit_with_failed_tools_reports_error(self):
        """无参数。同步入口保留原生零退出码时的回合业务失败。"""
        rows = [
            {"type": "item.completed", "item": {"type": "command_execution", "status": "failed"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "无法读取源码"}},
            {"type": "turn.completed"},
        ]
        self.manager.run.return_value.stdout = "\n".join(map(json.dumps, rows)).encode("utf-8")
        args = {"action": "run", "workspace": "test", "prompt": "读取文件"}
        value = self.executor.execute("codex", args)
        self.assertTrue(value["isError"])
        self.assertFalse(value["structuredContent"]["ok"])
        self.assertIn("工具调用均未成功", value["structuredContent"]["text"])

    def test_native_failure_and_timeout_are_visible(self):
        """无参数；非零退出码和超时均保留失败，MCP 不伪装为成功。"""
        self.manager.run.return_value.returncode = 7
        with patch("pluginService.plugins.coding.OpenCodeCommand.OpenCodeCommand.major_version", return_value=1):
            result = self.executor.execute("opencode", {"action": "stats"})
        self.assertTrue(result["isError"])
        self.assertIn("退出码7", result["content"][0]["text"])

    def test_codex_resume_and_structured_content(self):
        """无参数；续会话沿已登记工作区执行，返回可供统一客户端使用的结构化回执。"""
        value = self.executor.execute("codex", {"action": "resume", "workspace": "test",
                                                "sessionId": "last", "prompt": "继续"})
        self.assertEqual(self.manager.run.call_args.args[0],
                         ["codex.exe", "exec", "resume", "--last", "--skip-git-repo-check",
                          "--json", "-s", "workspace-write", "继续"])
        self.assertEqual(value["structuredContent"], {"ok": True, "text": "done"})
        error = subprocess.TimeoutExpired(["fake"], 1)
        with patch.object(CodexExecutor, "execute", side_effect=error):
            result = self.call_coding({"id": 1, "method": "tools/call",
                      "params": {"name": "server_codex", "arguments": {"action": "run"}}})
        self.assertTrue(result["result"]["isError"])
        self.assertIn("timed out", result["result"]["content"][0]["text"])

    def test_process_manager_propagates_timeout(self):
        """无参数；同步入口委托统一运行器，超时异常不会被吞。"""
        error = subprocess.TimeoutExpired(["fake"], 1)
        with patch("kernel.process.ProcessManager.run_hidden", side_effect=error) as run:
            with self.assertRaises(subprocess.TimeoutExpired):
                ProcessManager(self.root).run(["fake"], env={}, timeout=1)
        run.assert_called_once_with(["fake"], cwd=str(self.root), env={}, capture_output=True,
                                    timeout=1, shell=False, input=None, check=False)

    def test_schema_and_plugin_scope(self):
        """无参数；非法参数和跨插件调用不进入执行器。"""
        with patch.object(CodexExecutor, "execute") as run:
            for params in ({"name": "server_codex", "arguments": {"action": "shell"}},
                           {"name": "windows_tools", "arguments": {}}):
                result = self.call_coding({"id": 1, "method": "tools/call", "params": params})
                self.assertEqual(result["error"]["code"], -32602)
        run.assert_not_called()

    def test_independent_config_defaults_and_wrapper_rejection(self):
        """无参数；缺配置默认禁用，独立 JSON 加载；Windows Shell 包装器不能运行。"""
        self.assertEqual(CodexExecutor(self.root).config, {})
        path = self.root / "config"
        path.mkdir(exist_ok=True)
        (path / "executionConfig.json").write_text(json.dumps(self.executor.config), encoding="utf-8")
        self.assertEqual(CodexExecutor(self.root).config, self.executor.config)
        if os.name == "nt":
            self.executor.config["binaries"]["codex"] = "codex.cmd"
            with self.assertRaisesRegex(ValueError, "Shell"):
                self.executor.execute("codex", {"action": "run", "workspace": "test", "prompt": "x"})
            self.manager.run.assert_not_called()

    def test_cancel_uses_persisted_job_device(self):
        """已有任务取消必须沿用回执中的设备与引擎，不重新选择设备。"""
        from pluginService.plugins.coding.CodingJobRouter import CodingJobRouter
        router = CodingJobRouter.__new__(CodingJobRouter)
        router.home = self.root / "dispatch"
        router.home.mkdir()
        router.settings = {"engine": "codex"}
        router.PROTOCOLS = CodingJobRouter.PROTOCOLS
        router.gateway = Mock()
        ident = "a" * 32
        (router.home / (ident + ".json")).write_text(json.dumps({
            "jobId": ident, "device": None, "engine": "codex", "state": "running"}), encoding="utf-8")
        router.gateway.dispatch.return_value = {"ok": True, "state": "cancelling"}
        result = router.cancel_task(ident)
        self.assertEqual(result["state"], "cancelling")
        router.gateway.dispatch.assert_called_once_with("server", "codex_job",
                                                        {"action": "cancel", "jobId": ident}, nested=True)
        self.assertEqual(json.loads((router.home / (ident + ".json")).read_text())["state"], "running")

    def test_cancel_mcp_result_and_schema(self):
        """取消请求经过真实插件及 MCP 格式校验；非法 ID 不进入路由，取消失败保持 isError。"""
        target = "pluginService.plugins.coding.CodingJobRouter.CodingJobRouter.cancel_task"
        key = "d" * 32
        message = {"id": 1, "method": "tools/call", "params": {
            "name": "server_codex", "arguments": {"action": "cancel", "jobId": key}}}
        with patch(target, return_value={"ok": True, "jobId": key, "state": "cancelling"}) as cancel:
            result = self.call_coding(message)["result"]
            self.assertFalse(result["isError"])
            self.assertEqual(json.loads(result["content"][0]["text"])["state"], "cancelling")
            cancel.assert_called_once_with(key, "codex")
        with patch(target, side_effect=RuntimeError("未确认")):
            self.assertTrue(self.call_coding(message)["result"]["isError"])
        message["params"]["arguments"]["jobId"] = "invalid"
        with patch(target) as cancel:
            self.assertEqual(self.call_coding(message)["error"]["code"], -32602)
            cancel.assert_not_called()
