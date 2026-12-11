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
                                          "DSH_WEIXIN_PROBE_LOG": str(self.root / "runtime/weixin-probe.log")})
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
        runtime.mkdir()
        rows = [{"at": "2026-12-11T08:00:00Z", "scope": "state", "event": "delivery.received",
                 "data": {"delivery_id": "item-1", "token": "secret-token"}},
                {"at": "2026-12-11T08:00:01Z", "scope": "inbound", "event": "message.inject",
                 "data": {"delivery_id": "item-1", "status": "ok", "secret": "private-text"}},
                {"at": "2026-12-11T08:01:00Z", "scope": "state", "event": "delivery.received",
                 "data": {"delivery_id": "item-2"}}]
        (runtime / "weixin-probe.log").write_text(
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


if __name__ == "__main__":
    unittest.main()
