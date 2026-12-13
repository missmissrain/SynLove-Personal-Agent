"""功能：验证主动运行摘要通过 Channels HTTP 获取通道探针。
实现：使用临时目录与真实网关 HTTP，验证模型切换、通知异常及源日志删除后的状态。
注册参数：无；由 unittest 自动发现，不访问外部服务。
"""
import json
import os
import tempfile
import time
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from channels.GatewayService import GatewayService
from kernel.transport.HttpJson import JsonHttpClient
from tools.RuntimeTelemetry import RuntimeTelemetry
from coreService.CoreServiceHost import CoreServiceHost
from kernel.registry.ServiceCatalog import ServiceCatalog


ROOT = Path(__file__).resolve().parents[1]


class RuntimeTelemetryTests(unittest.TestCase):
    """验证通道事件在真实服务边界上仍能生成原有运行摘要。"""

    def setUp(self):
        """无参数；准备临时服务目录与真实 Channels HTTP。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        cfg = self.root / "config"
        cfg.mkdir()
        (cfg / "modelConfig.json").write_text("{}", encoding="utf-8")
        self.catalog = json.loads((ROOT / "config/serviceConfig.example.json").read_text("utf-8"))
        self.catalog["services"]["core"].update({"apiKeyRef": "", "apiKeyEnv": ""})
        self.config_path = cfg / "serviceConfig.json"
        self.config_path.write_text(json.dumps(self.catalog), encoding="utf-8")
        self.patch = patch.dict(os.environ, {"SYNLOVE_MODEL_CONFIG_DIR": str(cfg),
                                          "SYNLOVE_SERVICE_CONFIG": str(self.config_path),
                                          "DSH_WEIXIN_PROBE_LOG": str(self.root / "runtime/core-not-channels.log")})
        self.patch.start()
        self.gateway = GatewayService(self.root, port=0).start()
        deadline = time.monotonic() + 3
        while self.gateway.server is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(self.gateway.server)
        self.catalog["services"]["channels"]["baseURL"] = (
            f"http://127.0.0.1:{self.gateway.server.server_port}/v1")
        self.core = CoreServiceHost("core", ServiceCatalog(self.config_path, root=self.root), root=self.root)
        self.core_thread = threading.Thread(target=self.core.serve, args=("127.0.0.1", 0), daemon=True)
        self.core_thread.start()
        deadline = time.monotonic() + 5
        while self.core.server is None and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertIsNotNone(self.core.server)
        self.catalog["services"]["core"]["baseURL"] = "http://127.0.0.1:%d/v1" % self.core.server.server_address[1]
        self.config_path.write_text(json.dumps(self.catalog), encoding="utf-8")

    def tearDown(self):
        """无参数；关闭网关并清理临时环境。"""
        if self.gateway.server is not None:
            self.gateway.server.shutdown()
            self.gateway.server.server_close()
        if hasattr(self, "core") and self.core.server is not None:
            self.core.server.shutdown()
            self.core.server.server_close()
            self.core_thread.join(5)
        self.patch.stop()
        self.temp.cleanup()

    def test_channel_events_contribute_to_runtime_summary(self):
        """无参数；真实 HTTP 保留模型切换与通知统计，原始通道日志不由调用方打开。"""
        runtime = self.root / "runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        at = datetime.now(timezone.utc).isoformat()
        (runtime / "llm-probe.log").write_text(json.dumps({
            "at": at, "kind": "request", "model": "fixture"}) + "\n", encoding="utf-8")
        rows = [{"at": at, "scope": "failover", "event": "model.switched"},
                {"at": at, "scope": "agent-task", "event": "notice.deferred",
                 "data": {"taskId": "task-1", "token": "private-token"}},
                {"at": at, "scope": "inbound", "event": "agent.error"}]
        probe = runtime / "channels/probes.jsonl"
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        noise = json.dumps({"at": at, "scope": "outbound", "event": "outbox.sent"}) + "\n"
        with probe.open("a", encoding="utf-8") as stream:
            stream.write(noise * (9 * 1024 * 1024 // len(noise) + 1))
        report = RuntimeTelemetry(self.root, hours=1).build()
        self.assertIn("fixture 1", report)
        self.assertIn("模型自动切换 1 次", report)
        self.assertIn("任务通知异常涉及 1 个任务", report)
        self.assertIn("代理错误", report)
        self.assertNotIn("private-token", report)
        base = self.catalog["services"]["channels"]["baseURL"].removesuffix("/v1")
        http = JsonHttpClient(base)
        path = "/v1/probes/summary?since=" + str(time.time() - 3600)
        self.assertEqual(http.request_json("GET", path)["noticeTasks"], 1)
        self.assertEqual(http.request_response("GET", "/v1/probes/summary?since=nan",
                         accept_errors=True)[0], 400)
        self.assertEqual(http.request_response("GET", path,
                         headers={"Origin": "https://example.test"}, accept_errors=True)[0], 403)
        self.catalog["services"]["channels"]["baseURL"] = "http://127.0.0.1:1/v1"
        self.config_path.write_text(json.dumps(self.catalog), encoding="utf-8")
        self.assertIn("通道探针暂不可用", RuntimeTelemetry(self.root, hours=1).build())


if __name__ == "__main__":
    unittest.main()
