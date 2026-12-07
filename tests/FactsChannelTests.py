"""功能：验证 QQ/微信通道状态由 Facts 服务统一提供。

实现：用临时租约、队列和状态库构造真实只读快照，再通过 HTTP 客户端验证协议。
注册参数：无；由 unittest 自动发现。
"""

import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "backend-service"))

from facts.ChannelConnections import ChannelConnections
from kernel.transport.HttpJson import JsonHttpClient
from facts.FactsClient import FactsClient
from facts.FactsService import FactsService
from facts.qq.QqChannelFact import QqChannelFact
from facts.weixin.WeixinChannelFact import WeixinChannelFact


class FactsChannelTests(unittest.TestCase):
    """通道层只能从 Facts HTTP 读取 QQ/微信状态。"""

    def setUp(self):
        """无参数；创建临时事实源和 Facts HTTP 服务。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        dsh = self.root / "runtime/dsh"
        dsh.mkdir(parents=True)
        (dsh / "qq-outbox.json").write_text(json.dumps({"rows": [
            {"status": "pending", "created_at": time.time()}]}), encoding="utf-8")
        db = dsh / "weixin-state.db"
        with closing(sqlite3.connect(db)) as connection, connection:
            connection.executescript("""
                CREATE TABLE delivery(status TEXT, received_at REAL);
                CREATE TABLE outbox(status TEXT);
                INSERT INTO delivery VALUES ('received', strftime('%s','now'));
                INSERT INTO outbox VALUES ('pending');
            """)
        self.service = FactsService(self.root, port=0, channel_facts={
            "qq": QqChannelFact(self.root),
            "weixin": WeixinChannelFact(self.root),
        })
        self.thread = threading.Thread(target=self.service.serve_forever, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 3
        while self.service.server is None and self.thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(self.service.server)
        self.client = FactsClient("http://127.0.0.1:%d" % self.service.server.server_port)

    def tearDown(self):
        """无参数；停止临时 HTTP 服务并删除测试数据。"""
        self.service.server.shutdown()
        self.service.server.server_close()
        self.thread.join(3)
        self.temp.cleanup()

    def test_channel_snapshots_are_read_through_facts(self):
        """无参数；QQ 与微信端点返回协议身份和原有状态字段。"""
        qq = self.client.channel("qq")
        weixin = self.client.channel("weixin")
        self.assertEqual(qq["state"], "offline")
        self.assertEqual(qq["outbox"]["pending"], 1)
        self.assertTrue(weixin["connected"])
        self.assertEqual(weixin["outbox"]["pending"], 1)

    def test_connection_evidence_is_projected_by_facts(self):
        """真实 HTTP 请求验证在线、登录失效、重连和旧探针清除。"""
        cfg = self.root / "config"
        cfg.mkdir()
        (cfg / "secrets.json").write_text(json.dumps({
            "weixin": {"token": "fixture"}, "qq": {"appId": "fixture", "clientSecret": "fixture"},
        }), encoding="utf-8")
        lease = {"pid": os.getpid(), "heartbeat_at": time.time() * 1000,
                 "process_started_at": (time.time() - 10) * 1000}
        connections = ChannelConnections(self.root, lambda: lease, lambda pid: pid == os.getpid())
        connections.paths.qq_lock = self.root / "runtime/dsh/qq-gateway.pid"
        connections.paths.qq_lock.write_text(str(os.getpid()), encoding="utf-8")
        connections.probe = self.root / "runtime/weixin-probe.log"
        self.service.channel_facts["connections"] = connections
        http = JsonHttpClient("http://127.0.0.1:%d" % self.service.server.server_port)
        path = "/v1/facts/channels/connections"

        def publish(poll, gateway=None):
            """poll 与 gateway 为本轮测试事件，重写文件以覆盖日志轮转。"""
            at = datetime.now(timezone.utc).isoformat()
            rows = [{"event": poll, "scope": "ingress", "at": at}]
            if gateway:
                rows.append({"event": "qq.gateway", "at": at, "data": {"message": gateway}})
            connections.probe.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

        publish("poll.idle", "gateway READY")
        self.assertEqual(http.request_json("GET", path)["value"], {"weixin": "connected", "qq": "connected"})
        publish("poll.auth_required", "gateway 断开")
        self.assertEqual(http.request_json("GET", path)["value"], {"weixin": "auth", "qq": "reconnecting"})
        publish("poll.idle")
        lease["heartbeat_at"] -= 300_000
        self.assertEqual(http.request_json("GET", path)["value"], {"weixin": "offline", "qq": "unknown"})

    def test_invalid_channel_rejected_before_http(self):
        """name 为未知通道时立即拒绝，避免形成隐式事实源。"""
        with self.assertRaises(ValueError):
            self.client.channel("mail")

    def test_collectors_do_not_modify_sources(self):
        """无参数；采集器只读，不改变队列和微信表内容。"""
        before = (self.root / "runtime/dsh/qq-outbox.json").read_text(encoding="utf-8")
        QqChannelFact(self.root).snapshot()
        after = (self.root / "runtime/dsh/qq-outbox.json").read_text(encoding="utf-8")
        self.assertEqual(before, after)
        with closing(sqlite3.connect(self.root / "runtime/dsh/weixin-state.db")) as connection, connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM delivery").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
