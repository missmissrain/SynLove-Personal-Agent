"""功能：验证主动服务经插件 HTTP 执行编码任务并领取完整补丁。
实现：真实回环 HTTP、临时目录和假编码执行器，覆盖授权、工作区约束与附件摘要。
注册参数：无；使用随机监听端口，不调用真实终端或编码模型。
"""
import json
import os
import tempfile
import threading
import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from kernel.storage.ArtifactStore import ArtifactStore
from kernel.transport.HttpJson import JsonHttpClient
from pluginService.client.CodingTaskClient import CodingTaskClient
from pluginService.plugins.coding.Plugin import Plugin
from pluginService.service.CodingTaskService import CodingTaskService
from pluginService.service.PluginHttpHandler import PluginHttpHandler
from pluginService.service.PluginServiceApp import PluginServiceApp
from pluginService.service.mcp.PluginMcp import PluginMcp


class CodingTaskBoundaryTests(unittest.TestCase):
    """核实编码执行器只在插件服务内运行，补丁跨 HTTP 可校验。"""

    def test_authenticated_dispatch_and_patch_round_trip(self):
        """无参数；维护源码任务经真实 HTTP 返回补丁，越界工作区和错误凭据均拒绝。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            work = root / "fork" / "project"
            work.mkdir(parents=True)
            other = root / "outside"
            other.mkdir()
            files = ArtifactStore(root / "runtime/pluginService/files")
            executor = Mock()
            executor.execute_task.return_value = {
                "text": "已完成", "patch": b"diff --git a/a b/a\n", "device": "server",
                "jobId": "a" * 32}
            executor.start_task.return_value = {"ok": True, "jobId": "a" * 32,
                                                "state": "running", "device": "server"}
            executor.status_task.return_value = {"ok": True, "jobId": "a" * 32,
                                                 "state": "done", "device": "server"}
            executor.cancel_task.return_value = {"ok": True, "jobId": "a" * 32,
                                                 "state": "cancelling", "device": "server"}
            executor.result_task.return_value = executor.execute_task.return_value
            source = Path(__file__).resolve().parents[1]
            app = PluginServiceApp(source / "pluginService")
            tasks = CodingTaskService(root, app, files)
            app.plugin = Mock(return_value=Plugin(root, executor=executor,
                                                  config={"taskService": tasks}))
            token = "fixture-token-" + "x" * 32
            service = SimpleNamespace(token=token, files=files, coding_tasks=tasks,
                                      mcp=PluginMcp(app))

            server = ThreadingHTTPServer(("127.0.0.1", 0), partial(PluginHttpHandler, service=service))
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                base = "http://127.0.0.1:%d" % server.server_port
                config = root / "config"
                config.mkdir()
                (config / "serviceConfig.json").write_text(json.dumps({
                    "version": 1, "services": {"plugins": {"baseURL": base,
                        "management": "external", "timeoutSeconds": 120,
                        "apiKeyEnv": "CODING_BOUNDARY_TOKEN"}}}), encoding="utf-8")
                with patch.dict(os.environ, {"CODING_BOUNDARY_TOKEN": token,
                                             "SYNLOVE_SERVICE_CONFIG": str(config / "serviceConfig.json")}):
                    result = CodingTaskClient(root).execute_task(
                        {"engine": "codex"}, "整理源码", work, 90, purpose="nightlyMaintenance")
                    self.assertEqual(result["patch"], b"diff --git a/a b/a\n")
                    self.assertEqual(result["device"], "server")
                    self.assertEqual(executor.start_task.call_args.args[2], work)
                    executor.status_task.assert_called_once()
                    executor.result_task.assert_called_once_with({"engine": "codex"}, "a" * 32, with_patch=True)
                    cancelled = CodingTaskClient(root).cancel_task({"engine": "codex"}, "a" * 32)
                    self.assertEqual(cancelled["state"], "cancelling")
                    executor.cancel_task.assert_called_once_with({"engine": "codex"}, "a" * 32)
                    bad = JsonHttpClient(base, token="wrong")
                    for size in (2, 65536, 300000):
                        for _ in range(4):
                            status, _ = bad.request_response("POST", "/mcp", b"x" * size, accept_errors=True)
                            self.assertEqual(status, 401)
                    rejected = CodingTaskClient(root).mcp.call_tool("coding_dispatch", {
                        "operation": "start", "purpose": "nightlyMaintenance", "settings": {}, "prompt": "越界",
                        "work": str(other), "timeoutSec": 90})
                    self.assertTrue(rejected["isError"])
                    self.assertIn("fork", rejected["content"][0]["text"])
                    executor.result_task.return_value = {
                        "text": "结果", "patch": b"diff\n", "device": "server"}
                    invalid = CodingTaskClient(root).mcp.call_tool("coding_dispatch", {
                        "operation": "result", "purpose": "skillReview", "settings": {},
                        "jobId": "a" * 32})
                    self.assertTrue(invalid["isError"])
                    self.assertIn("回执无效", invalid["content"][0]["text"])
            finally:
                server.shutdown()
                worker.join(5)
                server.server_close()
