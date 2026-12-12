"""功能：验证能力筛选先于访问及派单、完整健康 URL 与拒绝重定向。
实现：真实 CLI、随机端口 HTTP 及跨探针编排；不访问真实设备、不发通知。
注册参数：无，临时报告和 HTTP 服务测试后清理。
"""
import io
import json
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from fixtures.ProbeHttpFixture import ProbeHttpFixture
from tools.VerifyCapabilities import main
from verification.CapabilityCatalog import CapabilityCatalog
from verification.HttpProbe import HttpProbe
from verification.Probes.ServiceHealthProbe import ServiceHealthProbe


class CapabilityProbeBoundaryTests(unittest.TestCase):
    """验证执行边界而非事后裁掉结果。"""

    def start_server(self):
        """无参数；启动随机端口服务器并按 shutdown/join/close 顺序回收。"""
        server = ThreadingHTTPServer(("127.0.0.1", 0), ProbeHttpFixture)
        server.calls = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        return server

    def test_cli_exact_selection_only_calls_notebook_mcp(self):
        """无参数；真实 CLI 精确选择记事簿，其他 HTTP/设备/模型调用均不发生。"""
        with tempfile.TemporaryDirectory() as out, \
                patch("verification.Probes.MemoryProbe.MemoryClient") as memory, \
                patch("verification.Probes.TerminalProbe.facts_client") as facts, \
                patch("verification.Probes.VoiceProbe.ModelHub") as model, \
                patch.object(HttpProbe, "_request", side_effect=AssertionError("unselected network")) as network, \
                patch("tools.VerifyCapabilities.read_git_head", return_value="fixture"), \
                redirect_stdout(io.StringIO()):
            memory.return_value.call.return_value = {"entries": [{"summary": "private"}]}
            self.assertEqual(main(["--only", "memory-notebook", "--out", out]), 0)
            report = json.loads((Path(out) / "latest.json").read_text(encoding="utf-8"))
            self.assertEqual([row["id"] for row in report["results"]], ["memory-notebook"])
            self.assertNotIn("private", json.dumps(report))
            memory.return_value.call.assert_called_once_with(
                "notebook_call", {"operation": "notebook_entries", "params": {}})
            facts.assert_not_called()
            model.assert_not_called()
            network.assert_not_called()

    def test_unknown_filter_fails_without_access(self):
        """无参数；未知筛选输出失败而非零项通过，不解析未选择服务配置。"""
        records = CapabilityCatalog("missing-root").run(only="no-such-case")
        self.assertEqual([row.case_id for row in records], ["selection-empty"])
        self.assertFalse(records[0].ok)

    def test_case_failure_is_not_reported_as_success(self):
        """无参数；MCP 异常脱敏且保留该案例失败，不泄露原始异常中的令牌。"""
        with patch("verification.Probes.MemoryProbe.MemoryClient") as memory:
            memory.return_value.call.side_effect = RuntimeError("secret-fixture-token")
            record = CapabilityCatalog(".").run(only="memory-notebook")[0]
        self.assertFalse(record.ok)
        self.assertEqual(record.case_id, "memory-notebook")
        self.assertNotIn("secret-fixture-token", json.dumps(record.to_dict()))

    def test_real_health_request_preserves_prefix(self):
        """无参数；真实请求保留代理前缀，精确筛选不读取其它登记。"""
        server = self.start_server()
        base = "http://127.0.0.1:%d/proxy/v1" % server.server_port
        with patch("verification.Probes.ServiceHealthProbe.ServiceCatalog") as catalog:
            catalog.return_value.get_service.return_value = {"baseURL": base}
            record = ServiceHealthProbe(".", HttpProbe(), {}).run(only="service-models")[0]
            catalog.return_value.get_service.assert_called_once_with("modelhub")
        self.assertTrue(record.ok)
        self.assertEqual(server.calls, [("/proxy/health", None)])

    def test_redirect_does_not_forward_authorization(self):
        """无参数；携带凭据的请求遇到跳转不跟随到另一端口。"""
        first, second = self.start_server(), self.start_server()
        first.redirect = "http://127.0.0.1:%d/health" % second.server_port
        status, _, _ = HttpProbe().get_json("http://127.0.0.1:%d/redirect" % first.server_port,
                                          headers={"Authorization": "Bearer fixture"})
        self.assertEqual(status, 302)
        self.assertEqual(second.calls, [])
