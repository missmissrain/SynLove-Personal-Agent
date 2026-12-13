"""功能：验证自修证据经 Channels 服务读取通道探针。
实现：临时日志、真实 HTTP 网关与 linkSupervisor 联测，检查脱敏及不可用提示。
注册参数：无；由 unittest 自动发现。
"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from channels.GatewayService import GatewayService
from kernel.transport.HttpJson import JsonHttpClient
from tools.linkSupervisor import linkSupervisor


class ChannelRepairEvidenceTests(unittest.TestCase):
    """验证自修证据跨服务归属与保密边界。"""

    def setUp(self):
        """无参数；建立临时配置、日志和真实网关。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        cfg = self.root / "config"
        cfg.mkdir()
        (cfg / "modelConfig.json").write_text("{}", encoding="utf-8")
        catalog = json.loads((Path(__file__).resolve().parents[1] /
                              "config/serviceConfig.example.json").read_text("utf-8"))
        self.config_path = cfg / "serviceConfig.json"
        self.config_path.write_text(json.dumps(catalog), encoding="utf-8")
        self.patch = patch.dict(os.environ, {"SYNLOVE_MODEL_CONFIG_DIR": str(cfg),
                                          "SYNLOVE_SERVICE_CONFIG": str(self.config_path),
                                          "DSH_WEIXIN_PROBE_LOG": str(self.root / "runtime/core-not-channels.log")})
        self.patch.start()
        self.gateway = GatewayService(self.root, port=0).start()
        deadline = time.monotonic() + 3
        while self.gateway.server is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(self.gateway.server)
        self.base = f"http://127.0.0.1:{self.gateway.server.server_port}"
        catalog["services"]["channels"]["baseURL"] = self.base + "/v1"
        self.config_path.write_text(json.dumps(catalog), encoding="utf-8")

    def tearDown(self):
        """无参数；停止网关并清理测试文件。"""
        if self.gateway.server is not None:
            self.gateway.server.shutdown()
            self.gateway.server.server_close()
        self.patch.stop()
        self.temp.cleanup()

    def test_supervisor_uses_redacted_channel_evidence(self):
        """无参数；验证错误证据到达自修入口，凭据不泄漏且跨源拒绝。"""
        runtime = self.root / "runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        row = {"at": "2026-12-11T08:00:00Z", "scope": "inbound", "event": "agent.error",
               "data": {"message": "failed to mount token=fixture-secret"}}
        (runtime / "channels").mkdir(exist_ok=True)
        (runtime / "channels/probes.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
        (runtime / "link-supervisor.log").write_text("local recovery failed\n", encoding="utf-8")
        report = linkSupervisor(self.root)._evidence()
        self.assertIn("agent.error", report)
        self.assertIn("local recovery failed", report)
        self.assertNotIn("fixture-secret", report)
        http = JsonHttpClient(self.base)
        status, _ = http.request_response("GET", "/v1/probes/repair-evidence",
                                          headers={"Origin": "https://other.test"}, accept_errors=True)
        self.assertEqual(status, 403)
        self.gateway.server.shutdown()
        self.gateway.server.server_close()
        self.gateway.server = None
        self.assertIn("通道探针暂不可用", linkSupervisor(self.root)._evidence())


if __name__ == "__main__":
    unittest.main()
