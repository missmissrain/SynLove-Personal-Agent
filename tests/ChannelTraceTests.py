"""功能：验证通道投递追踪通过真实 Channels HTTP 工作。
实现：临时探针文件、真实网关与命令行视图联测，检查默认目标、脱敏与拒绝跨源。
注册参数：无；由 unittest 自动发现，不连接生产服务。
"""
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from channels.GatewayService import GatewayService
from kernel.transport.HttpJson import JsonHttpClient
from tools.ChannelTrace import ChannelTrace


class ChannelTraceTests(unittest.TestCase):
    """验证真实服务边界上的投递追踪。"""

    def setUp(self):
        """无参数；建立临时服务目录并启动本机 Channels 网关。"""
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
        """无参数；停止网关并清理临时环境。"""
        if self.gateway.server is not None:
            self.gateway.server.shutdown()
            self.gateway.server.server_close()
        self.patch.stop()
        self.temp.cleanup()

    def test_trace_uses_channel_http_and_redacts_data(self):
        """无参数；验证最新投递、显式 ID、参数保护和敏感数据不会外泄。"""
        runtime = self.root / "runtime"
        runtime.mkdir(parents=True, exist_ok=True)
        rows = [{"at": "2026-12-11T08:00:00Z", "scope": "state", "event": "delivery.received",
                 "data": {"delivery_id": "item-1", "token": "secret-token"}},
                {"at": "2026-12-11T08:00:01Z", "scope": "inbound", "event": "message.inject",
                 "data": {"delivery_id": "item-1", "status": "ok", "secret": "private-text"}},
                {"at": "2026-12-11T08:01:00Z", "scope": "state", "event": "delivery.received",
                 "data": {"delivery_id": "item-2"}}]
        (runtime / "channels").mkdir(exist_ok=True)
        (runtime / "channels/probes.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        view = io.StringIO()
        with redirect_stdout(view):
            self.assertEqual(ChannelTrace(self.root).run("item-1"), 0)
        self.assertIn("② 登记投递", view.getvalue())
        self.assertIn("④ 注入 agent", view.getvalue())
        self.assertNotIn("secret-token", view.getvalue())
        self.assertNotIn("private-text", view.getvalue())
        with redirect_stdout(view):
            self.assertEqual(ChannelTrace(self.root).run(), 0)
        self.assertIn("追踪 delivery_id = item-2", view.getvalue())
        http = JsonHttpClient(self.base)
        self.assertEqual(http.request_response("GET", "/v1/probes/trace?limit=10001",
                         accept_errors=True)[0], 400)
        self.assertEqual(http.request_response("GET", "/v1/probes/trace",
                         headers={"Origin": "https://other.test"}, accept_errors=True)[0], 403)

    def test_probe_ingress_owns_file_and_rejects_partial_bad_batch(self):
        """真实HTTP提交只写Channels私有日志；拒绝跨源、脱敏凭据且整批校验后才落盘。"""
        http = JsonHttpClient(self.base)
        row = {"at": "2026-12-13T08:00:00Z", "scope": "inbound", "event": "agent.error",
               "data": {"message": "failed Bearer private-fixture", "token": "never-save"}}
        status, _ = http.request_response("POST", "/v1/probes/events",
            json.dumps({"events": [row]}).encode(), headers={"Origin": "https://example.test"}, accept_errors=True)
        self.assertEqual(status, 403)
        reply = http.request_json("POST", "/v1/probes/events", {"events": [row]})
        self.assertEqual(reply["accepted"], 1)
        path = self.gateway.probes.path
        self.assertEqual(path, self.root / "runtime/channels/probes.jsonl")
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("private-fixture", text)
        self.assertNotIn("never-save", text)
        before = path.read_bytes()
        status, _ = http.request_response("POST", "/v1/probes/events",
            json.dumps({"events": [row, {"scope": "bad"}]}).encode(), accept_errors=True)
        self.assertEqual(status, 400)
        self.assertEqual(path.read_bytes(), before)

    def test_early_rejections_preserve_status_without_dispatch_or_persistence(self):
        """带正文跨源/鉴权/格式拒绝连续返回真实状态，不能触发协议进程、上传或探针写入。"""
        http = JsonHttpClient(self.base)
        paths = ['/v1/probes/events', '/v1/connectors/call', '/v1/connectors/cancel', '/v1/outbound/qq-voice']
        body = b'{"fixture":"body must be consumed"}'
        with patch.object(self.gateway.connectors, 'call') as call, \
                patch.object(self.gateway.connectors, 'cancel') as cancel, \
                patch('channels.GatewayService.ServiceCredential.resolve_key', return_value='fixture-key'):
            for _ in range(5):
                for path in paths:
                    with self.subTest(path=path):
                        status, value = http.request_response('POST', path, body,
                            headers={'Origin': 'https://other.test'}, accept_errors=True)
                        self.assertEqual(status, 403)
                        self.assertFalse(json.loads(value)['ok'])
                        self.assertEqual(http.request_response('POST', path, body, accept_errors=True)[0], 401)
            status, _ = http.request_response('POST', '/v1/outbound/qq-voice', body,
                token='fixture-key', headers={'Content-Type': 'application/json'}, accept_errors=True)
            self.assertEqual(status, 415)
            call.assert_not_called()
            cancel.assert_not_called()
        self.assertFalse(self.gateway.probes.path.exists())
        self.assertFalse((self.root / 'runtime/channels/outboundVoice').exists())



if __name__ == "__main__":
    unittest.main()
