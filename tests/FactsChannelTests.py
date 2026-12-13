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
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "backend-service"))

from facts.ChannelConnections import ChannelConnections
from channels.GatewayService import GatewayService
from kernel.transport.HttpJson import JsonHttpClient
from facts.FactsClient import FactsClient
from facts.FactsService import FactsService
from facts.qq.QqChannelFact import QqChannelFact
from facts.qq.QqRepository import QqRepository
from facts.weixin.WeixinChannelFact import WeixinChannelFact
from facts.weixin.StateRepository import StateRepository


class FactsChannelTests(unittest.TestCase):
    """通道层只能从 Facts HTTP 读取 QQ/微信状态。"""

    def setUp(self):
        """无参数；创建临时事实源和 Facts HTTP 服务。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        dsh = self.root / "runtime/dsh"
        dsh.mkdir(parents=True)
        self.qq_source = dsh / "qq-outbox.json"
        self.qq_source.write_text(json.dumps({"version": 1, "rows": [
            {"id": "pending", "target": {"userOpenid": "fixture"}, "text": "排队",
             "status": "pending", "attempt": 1, "next_at": 123, "sent_parts": [0],
             "dedupeKey": "task-pending"}], "receipts": {"task-sent": "sent"}}), encoding="utf-8")
        self.qq_repo = QqRepository(dsh / "qq-state.db")
        self.qq_repo.import_legacy_outbox(self.qq_source, lambda: None, lambda _: False)
        db = dsh / "weixin-state.db"
        with closing(sqlite3.connect(db)) as connection, connection:
            connection.executescript("""
                CREATE TABLE delivery(status TEXT, received_at REAL);
                CREATE TABLE outbox(status TEXT);
                INSERT INTO delivery VALUES ('received', strftime('%s','now'));
                INSERT INTO outbox VALUES ('pending');
            """)
        self.service = FactsService(self.root, port=0, channel_facts={
            "qq": QqChannelFact(self.root, self.qq_repo),
            "weixin": WeixinChannelFact(StateRepository(db)),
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
        if hasattr(self, "gateway") and self.gateway.server is not None:
            self.gateway.server.shutdown()
            self.gateway.server.server_close()
        if hasattr(self, "catalog_patch"):
            self.catalog_patch.stop()
        self.service.server.shutdown()
        self.service.server.server_close()
        self.thread.join(3)
        self.temp.cleanup()

    def _start_gateway(self):
        """无参数；以临时服务目录启动真实 Channels HTTP，返回探针日志路径。"""
        cfg = self.root / "config"
        cfg.mkdir(exist_ok=True)
        (cfg / "modelConfig.json").write_text("{}", encoding="utf-8")
        catalog = json.loads((ROOT / "config/serviceConfig.example.json").read_text(encoding="utf-8"))
        service_config = cfg / "serviceConfig.json"
        service_config.write_text(json.dumps(catalog), encoding="utf-8")
        probe = self.root / "runtime/channels/probes.jsonl"
        probe.parent.mkdir(parents=True, exist_ok=True)
        self.catalog_patch = patch.dict(os.environ, {
            "SYNLOVE_MODEL_CONFIG_DIR": str(cfg), "SYNLOVE_SERVICE_CONFIG": str(service_config),
            "DSH_WEIXIN_PROBE_LOG": str(probe)})
        self.catalog_patch.start()
        self.gateway = GatewayService(self.root, port=0).start()
        deadline = time.monotonic() + 3
        while self.gateway.server is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(self.gateway.server)
        catalog["services"]["channels"]["baseURL"] = (
            f"http://127.0.0.1:{self.gateway.server.server_port}/v1")
        service_config.write_text(json.dumps(catalog), encoding="utf-8")
        return probe

    def test_channel_snapshots_are_read_through_facts(self):
        """无参数；QQ 与微信端点返回协议身份和原有状态字段。"""
        qq = self.client.channel("qq")
        weixin = self.client.channel("weixin")
        self.assertEqual(qq["state"], "offline")
        self.assertEqual(qq["outbox"]["pending"], 1)
        self.assertTrue(weixin["connected"])
        self.assertEqual(weixin["outbox"]["pending"], 1)

    def test_qq_legacy_import_keeps_progress_and_never_replays(self):
        """迁移尊重活动旧网关，保留进度与回执，重启后不重复导入。"""
        repo = QqRepository(self.root / "cutover.db")
        with self.assertRaisesRegex(RuntimeError, "请先停止"):
            repo.import_legacy_outbox(self.qq_source, lambda: {"pid": 1}, lambda _: True)
        self.assertEqual(repo.list_pending({})["outbox"], [])
        repo.import_legacy_outbox(self.qq_source, lambda: None, lambda _: False)
        pending = repo.get({"id": "pending"})["outbox"]
        self.assertEqual((pending["attempt"], pending["next_at"], pending["sent_parts"]), (1, 123, [0]))
        self.assertEqual(repo.get({"id": "sent"})["delivery"], {"status": "sent"})
        repo.mark_sent({"id": "pending"})
        reopened = QqRepository(self.root / "cutover.db")
        reopened.import_legacy_outbox(self.qq_source, lambda: None, lambda _: False)
        self.assertEqual(reopened.list_pending({})["outbox"], [])
        self.assertEqual(reopened.get({"id": "pending"})["delivery"], {"status": "sent"})

    def test_qq_remote_snapshot_reads_owned_ledger(self):
        """远程模式使用 QQ 账本，缺库时返回未知且不创建文件。"""
        repo = QqRepository(self.root / "qq.db")
        self.service.channel_facts["qq"] = QqChannelFact(self.root, repo)
        self.assertEqual(self.client.channel("qq")["state"], "unknown")
        self.assertFalse(repo.database.path.exists())
        for value in ("one", "two"):
            repo.enqueue({"reply": {"text": value, "target": {"kind": "c2c", "id": "fixture"}}})
        repo.acquire_lease({"pid": os.getpid(), "startedAt": 1, "staleMs": 60000,
                            "accountId": "fixture", "ownerId": "fixture"})
        value = self.client.channel("qq")
        self.assertEqual(value["source"], "qq.db")
        self.assertEqual(value["outbox"]["pending"], 2)
        self.assertEqual(value["gateway"]["pid"], os.getpid())
        self.assertLess(value["lastEventAgeSeconds"], 5)

    def test_qq_remote_client_uses_facts_for_queue_and_lease(self):
        """真实 Node 客户端经 Facts 写入出站分段并释放租约。"""
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("需要 Node")
        repo = QqRepository(self.root / "qq-rpc.db")
        self.service.channel_facts["qq"] = QqChannelFact(self.root, repo)
        code = """
            import assert from 'node:assert/strict'
            import {QqStateRemoteClient} from './channels/connectors/qq/QqStateRemoteClient.ts'
            import {QqRemoteOutbox} from './channels/connectors/qq/QqRemoteOutbox.ts'
            const options = {base_url: process.argv[1]}
            const client = new QqStateRemoteClient(options)
            const outbox = new QqRemoteOutbox(client, async () => ({ok: true}), () => {})
            const target = {userOpenid: 'user'}
            const failed = await outbox.enqueue_reply({text: 'failed', target, dedupeKey: 'failed-task'})
            assert.deepEqual(await outbox.delivery_status(failed), {status: 'pending'})
            await client.mark_failed(failed, 'fixture error', 0, true)
            assert.deepEqual(await outbox.delivery_status(failed), {status: 'failed_terminal', error: 'fixture error'})
            const sent = await outbox.enqueue_reply({text: 'sent', target, dedupeKey: 'sent-task'})
            await outbox.drain_queue()
            const reopened = new QqRemoteOutbox(new QqStateRemoteClient(options))
            assert.deepEqual(await reopened.delivery_status(sent), {status: 'sent'})
            assert.equal(await reopened.enqueue_reply({text: 'sent', target, dedupeKey: 'sent-task'}), sent)
            assert.deepEqual(await reopened.delivery_status('unknown'), {status: 'missing'})
            const lease = {ownerId: 'owner', pid: 1, startedAt: 1, staleMs: 60000, accountId: 'fixture'}
            assert.equal(await client.acquire_lease(lease), true)
            assert.equal(await client.acquire_lease({...lease, ownerId: 'other'}), false)
            const item = await client.enqueue({text: 'fixture', target: {userOpenid: 'user'}})
            await client.mark_part_sent(item.id, 0)
            assert.deepEqual((await client.list_pending())[0].sent_parts, [0])
            await client.mark_sent(item.id)
            await client.release_lease('owner')
        """
        result = subprocess.run([node, "--input-type=module", "-e", code, self.client.transport.cfg["baseURL"]],
                                cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        self.assertEqual(repo.snapshot({}), {"outbox": {"failed_terminal": 1}, "lease": None})

    def test_connection_evidence_is_projected_by_facts(self):
        """真实 HTTP 请求验证在线、登录失效、重连和旧探针清除。"""
        cfg = self.root / "config"
        cfg.mkdir()
        (cfg / "secrets.json").write_text(json.dumps({
            "weixin": {"token": "fixture"}, "qq": {"appId": "fixture", "clientSecret": "fixture"},
        }), encoding="utf-8")
        lease = {"pid": os.getpid(), "heartbeat_at": time.time() * 1000,
                 "process_started_at": (time.time() - 10) * 1000}
        repo = QqRepository(self.root / "qq-connections.db")
        qq = QqChannelFact(self.root, repo)
        candidate = {"pid": os.getpid(), "ownerId": "qq", "accountId": "fixture",
                     "staleMs": 60_000, "startedAt": int((time.time() - 10) * 1000)}
        self.assertTrue(repo.acquire_lease(candidate)["acquired"])
        connections = ChannelConnections(self.root, lambda: lease, lambda pid: pid == os.getpid(),
                                         qq_lease=qq.read_lease)
        connections._credentials = lambda: {"weixin": True, "qq": True}
        probe = self._start_gateway()
        self.service.channel_facts["connections"] = connections
        http = JsonHttpClient("http://127.0.0.1:%d" % self.service.server.server_port)
        path = "/v1/facts/channels/connections"

        def publish(poll, gateway=None, expiry=None):
            """poll、gateway 与 expiry 分别模拟轮询、连接和 QQ 心跳。"""
            at = datetime.now(timezone.utc).isoformat()
            rows = [{"event": poll, "scope": "ingress", "at": at}]
            if gateway:
                rows.append({"event": "qq.gateway", "at": at, "data": {"message": gateway}})
            if expiry is not None or gateway:
                rows.append({"event": "qq.health", "at": at,
                             "data": {"pid": os.getpid(), "expires_at": expiry if expiry is not None else (time.time() + 60) * 1000,
                                      "phase": "ready" if gateway == "gateway READY" else "healthy" if not gateway else "reconnecting"}})
            probe.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

        unknown_preset = http.request_json("GET", path)["value"]["preset"]
        self.assertIsNone(unknown_preset["preset_ok"])
        publish("poll.idle", "gateway READY")
        self.assertEqual(http.request_json("GET", path)["value"],
                         {"weixin": "connected", "qq": "connected", "qqRecovery": "", "weixinStalledSince": None, "turnInFlight": False, "preset": unknown_preset})
        publish("poll.auth_required", "gateway 断开")
        self.assertEqual(http.request_json("GET", path)["value"],
                         {"weixin": "auth", "qq": "reconnecting", "qqRecovery": "", "weixinStalledSince": None, "turnInFlight": False, "preset": unknown_preset})
        publish("poll.idle")
        lease["heartbeat_at"] -= 300_000
        self.assertEqual(http.request_json("GET", path)["value"],
                         {"weixin": "offline", "qq": "unknown", "qqRecovery": "", "weixinStalledSince": None, "turnInFlight": False, "preset": unknown_preset})
        publish("poll.idle", expiry=(time.time() - 120) * 1000)
        self.assertEqual(self.client.channel("connections")["qqRecovery"], "QQ 协议心跳已过期")
        repo.release_lease(candidate)
        self.assertTrue(repo.acquire_lease({**candidate, "pid": 1234567})["acquired"])
        publish("poll.idle", expiry=(time.time() + 30) * 1000)
        self.assertEqual(self.client.channel("connections")["qqRecovery"], "")
        self.assertEqual(qq.read_lease()["pid"], 1234567)
        publish("poll.idle", expiry=(time.time() - 120) * 1000)
        self.assertTrue(self.client.channel("connections")["qqRecovery"])
        from tools import guardService
        from unittest.mock import patch
        with patch.object(guardService, "FactsClient", return_value=self.client), \
             patch.object(guardService, "network_online", return_value=True), \
             patch.object(guardService, "restart_stack") as restart:
            guardService.check_channel_health()
            restart.assert_called_once_with("QQ 网关进程不在（pid=1234567）")
            publish("poll.idle", expiry=(time.time() + 30) * 1000)
            restart.reset_mock()
            guardService.check_channel_health()
            restart.assert_not_called()
        now = time.time()
        poll = {"event": "poll.idle", "scope": "ingress",
                "at": datetime.fromtimestamp(now - 400, timezone.utc).isoformat()}
        network = {"event": "poll.network_error", "scope": "ingress",
                   "at": datetime.fromtimestamp(now - 450, timezone.utc).isoformat()}
        repo.release_lease(candidate)
        probe.write_text(json.dumps(poll) + "\n", encoding="utf-8")
        self.assertAlmostEqual(self.client.channel("connections")["weixinStalledSince"], now - 400, places=4)
        with probe.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(network) + "\n")
        self.assertIsNone(self.client.channel("connections")["weixinStalledSince"])
        with probe.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"event": "turn.begin", "at": datetime.now(timezone.utc).isoformat()}) + "\n")
        self.assertTrue(self.client.channel("connections")["turnInFlight"])
        with probe.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"event": "turn.done", "at": datetime.now(timezone.utc).isoformat()}) + "\n")
        self.assertFalse(self.client.channel("connections")["turnInFlight"])
        with probe.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"event": "preset.reload_failed", "at": datetime.now(timezone.utc).isoformat()}) + "\n")
        self.assertIs(self.client.channel("connections")["preset"]["preset_ok"], False)
        from types import SimpleNamespace
        connections.repository = SimpleNamespace(latest_injected_at=lambda: time.time() * 1000)
        self.assertIs(self.client.channel("connections")["preset"]["preset_ok"], True)

    def test_credentials_flow_from_channels_to_facts_without_secret_values(self):
        """真实 Channels 与 Facts HTTP 仅传配置布尔值，凭据变更后事实结论随之更新。"""
        cfg = self.root / "config"
        cfg.mkdir()
        (cfg / "modelConfig.json").write_text("{}", encoding="utf-8")
        catalog = json.loads((ROOT / "config/serviceConfig.example.json").read_text(encoding="utf-8"))
        service_config = cfg / "serviceConfig.json"
        service_config.write_text(json.dumps(catalog), encoding="utf-8")
        with patch.dict(os.environ, {"SYNLOVE_MODEL_CONFIG_DIR": str(cfg),
                                  "SYNLOVE_SERVICE_CONFIG": str(service_config)}), \
             patch("channels.WeixinCredentials.Path.home", return_value=self.root):
            gateway = GatewayService(self.root, port=0).start()
            try:
                deadline = time.monotonic() + 3
                while gateway.server is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertIsNotNone(gateway.server)
                base = f"http://127.0.0.1:{gateway.server.server_port}"
                catalog["services"]["channels"]["baseURL"] = base + "/v1"
                service_config.write_text(json.dumps(catalog), encoding="utf-8")
                self.service.channel_facts["connections"] = ChannelConnections(
                    self.root, lambda: None, lambda _pid: False)
                http = JsonHttpClient(base)
                route = "/v1/credentials/status"
                self.assertEqual(http.request_json("GET", route),
                                 {"ok": True, "weixin": False, "qq": False})
                self.assertEqual(self.client.channel("connections")["weixin"], "unconfigured")
                self.assertEqual(self.client.channel("connections")["qq"], "unconfigured")
                channel_cfg = cfg / "channels"
                channel_cfg.mkdir()
                catalog["services"]["channels"]["qqApiBaseURL"] = "http://127.0.0.1:1"
                catalog["services"]["facts"]["baseURL"] = "http://127.0.0.1:1/v1"
                service_config.write_text(json.dumps(catalog), encoding="utf-8")
                (channel_cfg / "WeixinSecrets.json").write_text(
                    json.dumps({"weixin": {"token": "private-token"}}), encoding="utf-8")
                (channel_cfg / "QqCredentials.json").write_text(
                    json.dumps({"appId": "fixture", "clientSecret": "private-secret"}), encoding="utf-8")
                value = http.request_json("GET", route)
                self.assertEqual(value, {"ok": True, "weixin": True, "qq": True})
                self.assertNotIn("private-", json.dumps(value))
                self.assertEqual(self.client.channel("connections")["qq"], "offline")
                probe = self.root / "runtime/channels/probes.jsonl"
                probe.parent.mkdir(parents=True, exist_ok=True)
                probe.write_text(json.dumps({"at": datetime.now(timezone.utc).isoformat(),
                    "scope": "ingress", "event": "poll.idle",
                    "data": {"message": "ready", "token": "private-token"}}) + "\n" +
                    json.dumps({"at": datetime.now(timezone.utc).isoformat(),
                        "scope": "outbound", "event": "outbox.sent",
                        "data": {"token": "private-token"}}) + "\n", encoding="utf-8")
                rows = http.request_json("GET", "/v1/probes/recent")
                self.assertTrue(rows["available"])
                self.assertEqual(len(rows["rows"]), 1)
                self.assertEqual(rows["rows"][0]["data"], {"message": "ready"})
                self.assertNotIn("private-token", json.dumps(rows))
                status, _ = http.request_response("GET", route,
                    headers={"Origin": "https://example.test"}, accept_errors=True)
                self.assertEqual(status, 403)
                status, _ = http.request_response("GET", "/v1/probes/recent",
                    headers={"Origin": "https://example.test"}, accept_errors=True)
                self.assertEqual(status, 403)
            finally:
                if gateway.server is not None:
                    gateway.server.shutdown()
                    gateway.server.server_close()

    def test_invalid_channel_rejected_before_http(self):
        """name 为未知通道时立即拒绝，避免形成隐式事实源。"""
        with self.assertRaises(ValueError):
            self.client.channel("mail")

    def test_weixin_maintenance_uses_owned_repository(self):
        """回环维护恢复临时账本的卡住投递，跨源请求没有副作用。"""
        from facts.weixin.StateRepository import StateRepository
        from tools.linkSupervisor import linkSupervisor
        repo = StateRepository(self.root / "maintenance.db")
        with repo.session() as state:
            state._db.execute("INSERT INTO delivery(delivery_id,user_id,status,received_at) VALUES(?,?,?,?)",
                              ("stuck", "fixture-user", "routing", 1))
            state._db.execute("INSERT INTO delivery(delivery_id,user_id,status,received_at,last_error) VALUES(?,?,?,?,?)",
                              ("failed", "fixture-user", "failed_terminal", int(time.time() * 1000), "fixture error"))
        self.service.channel_facts["connections"] = ChannelConnections(
            self.root, lambda: None, lambda pid: False, repository=repo)
        http = JsonHttpClient(f"http://127.0.0.1:{self.service.server.server_port}")
        status, _ = http.request_response("POST", "/v1/facts/channels/weixin/maintenance", b"{}",
                                          headers={"Origin": "https://example.test"}, accept_errors=True)
        self.assertEqual(status, 403)
        ledger = self.client.maintain_weixin()
        self.assertEqual(ledger["released"], 1)
        self.assertEqual(self.client.maintain_weixin()["released"], 0)
        supervisor = linkSupervisor(self.root)
        supervisor.state["last_attempt_at"] = time.time()
        supervisor.tick(reported_failures=ledger["recentFailures"])
        self.assertEqual(supervisor.state["seen_failures"], ["delivery:failed"])
        self.assertEqual(len(supervisor.state["pending_failures"]), 1)
        supervisor.tick(reported_failures=ledger["recentFailures"])
        self.assertEqual(len(supervisor.state["pending_failures"]), 1)

        self.assertEqual(self.client.maintain_weixin("nonterminal", True)["delivery"], 1)
        self.assertEqual(self.client.maintain_weixin("nonterminal", False)["delivery"], 1)
        self.assertEqual(self.client.maintain_weixin("debug", True)["delivery"], 1)
        self.assertEqual(self.client.maintain_weixin("debug", False)["delivery"], 1)
        self.assertEqual(self.client.maintain_weixin("debug", True)["delivery"], 0)

    def test_inbound_audit_cli_reads_facts_http(self):
        """命令行经真实 HTTP 获取审计结果和探针间隔。"""
        from io import StringIO
        from unittest.mock import patch
        from facts.weixin.StateRepository import StateRepository
        from tools import inboundAudit
        repo = StateRepository(self.root / "audit.db")
        now = time.time()
        with repo.session() as state:
            state._db.execute("INSERT INTO delivery(delivery_id,user_id,status,received_at) VALUES(?,?,?,?)",
                              ("audit", "fixture-user", "injected", int(now * 1000)))
        connections = ChannelConnections(self.root, lambda: None, lambda pid: False, repository=repo)
        probe = self._start_gateway()
        probe.write_text("".join(
            json.dumps({"event": "poll.idle", "at": datetime.fromtimestamp(stamp, timezone.utc).isoformat()}) + "\n"
            for stamp in (now - 800, now)
        ), encoding="utf-8")
        self.service.channel_facts["connections"] = connections
        with patch.object(inboundAudit, "FactsClient", return_value=self.client), patch("sys.stdout", new_callable=StringIO) as output:
            self.assertEqual(inboundAudit.main(["--hours", "1", "--json", "--probe"]), 0)
            result = json.loads(output.getvalue())
        self.assertEqual(result["summary"]["status"], {"injected": 1})
        self.assertIn("13", result["gaps"][0])

    def test_startup_recovers_interrupted_routing_via_facts(self):
        """真实 HTTP 验证启动恢复只结束中断的路由并可重复调用。"""
        repo = StateRepository(self.root / "startup.db")
        with repo.session() as state:
            for status in ("routing", "received"):
                state._db.execute("INSERT INTO delivery(delivery_id,user_id,status,received_at) VALUES(?,?,?,?)",
                                  (status, "fixture", status, 1))
        self.service.channel_facts["connections"] = ChannelConnections(
            self.root, lambda: None, lambda pid: False, repository=repo)
        self.assertEqual(self.client.maintain_weixin("startup")["released"], 1)
        self.assertEqual(self.client.maintain_weixin("startup")["released"], 0)
        with repo.session(initialize=False) as state:
            self.assertEqual(state.get_delivery("routing")["status"], "failed_terminal")
            self.assertEqual(state.get_delivery("received")["status"], "received")

    def test_weixin_diagnostics_and_preference_use_owned_state(self):
        """真实 HTTP 读取脱敏诊断，写入开关和拒绝跨源写入。"""
        from facts.weixin.StateRepository import StateRepository
        repo = StateRepository(self.root / "settings.db")
        self.service.channel_facts["connections"] = ChannelConnections(
            self.root, lambda: None, lambda pid: False, repository=repo)
        with self.assertRaises(RuntimeError):
            self.client.weixin_status()
        self.assertFalse(repo.database.path.exists())
        with repo.session() as state:
            state.set_meta("schema_version", "fixture")
            state.enqueue_outbox({"session_id": "s1", "user_id": "u1", "kind": "reply",
                                 "text": "private diagnostic fixture", "turn": 1})
        report = self.client.weixin_status()
        self.assertEqual(report["schemaVersion"], "fixture")
        self.assertNotIn("private diagnostic fixture", json.dumps(report))
        http = JsonHttpClient(f"http://127.0.0.1:{self.service.server.server_port}")
        path = "/v1/facts/channels/weixin/notification-preference"
        body = {"target": "codex", "enabled": False}
        status, _ = http.request_response("POST", path, json.dumps(body).encode(),
                                         headers={"Origin": "https://example.test"}, accept_errors=True)
        self.assertEqual(status, 403)
        self.assertEqual(http.request_json("POST", path, body)["value"], {"ok": True})
        with repo.session(initialize=False) as state:
            self.assertEqual(state.get_meta("notify.codex"), "0")

    def test_weixin_remote_client_persists_cursor_through_facts(self):
        """微信 Node 客户端经 Facts RPC 写入游标，并由所属账本读出。"""
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("需要 Node")
        repo = StateRepository(self.root / "rpc.db")
        self.service.channel_facts["connections"] = ChannelConnections(
            self.root, lambda: None, lambda pid: False, repository=repo)
        code = """
            import {StateRemoteClient} from './backend/packages/webhook/webhook-weixin/lib/types/state/stateRemoteClient.js'
            const client = new StateRemoteClient({base_url: process.argv[1]})
            await client.set_cursor('fixture-cursor')
            if (await client.get_cursor() !== 'fixture-cursor') process.exitCode = 1
            const lease = {owner_id: 'owner', pid: 1, process_started_at: 1, account_id: 'fixture', stale_ms: 30000}
            if (!await client.try_acquire_lease(lease)) process.exitCode = 1
            if (await client.try_acquire_lease({...lease, owner_id: 'other'})) process.exitCode = 1
            const sent = await client.enqueue_outbox({session_id: 'fixture', user_id: 'user', kind: 'reply', text: 'hello'})
            await client.mark_outbox_sent(sent.outbound_id)
            if ((await client.get_outbox(sent.outbound_id)).status !== 'sent') process.exitCode = 1
            const task = await client.enqueue_outbox({
              session_id: 'fixture', user_id: 'user', kind: 'assistant', text: 'done', client_id: 'task-fixture',
            })
            await client.enqueue_outbox({session_id: 'fixture', user_id: 'user', kind: 'progress', text: 'old'})
            if (await client.trim_pending_notices('fixture', 0) !== 1) process.exitCode = 1
            await client.mark_outbox_failed(task.outbound_id, 'failed_terminal', 'awaiting token')
            await client.prune_parked_results(1, Date.now() + 86400000)
            if ((await client.get_outbox(task.outbound_id))?.status !== 'failed_terminal') process.exitCode = 1
        """
        result = subprocess.run([node, "--input-type=module", "-e", code,
                                 f"http://127.0.0.1:{self.service.server.server_port}/v1"],
                                cwd=ROOT, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        with repo.session(initialize=False) as state:
            self.assertEqual(state.get_cursor(), "fixture-cursor")
        http = JsonHttpClient(f"http://127.0.0.1:{self.service.server.server_port}")
        path = "/v1/facts/channels/weixin"
        request = {"requestId": "fixture-replay", "message": {"method": "tools/call", "params": {
            "name": "state_bump_context_epoch", "arguments": {"userId": "fixture"},
        }}}
        result = http.request_json("POST", path + "/rpc", request)
        self.assertEqual(result, http.request_json("POST", path + "/rpc", request))
        self.assertEqual(result, http.request_json("GET", path + "/operations/fixture-replay"))
        with repo.session(initialize=False) as state:
            self.assertEqual(state.context_epoch("fixture"), 1)

    def test_collectors_do_not_modify_sources(self):
        """无参数；采集器只读，不改变队列和微信表内容。"""
        before = (self.root / "runtime/dsh/qq-outbox.json").read_text(encoding="utf-8")
        QqChannelFact(self.root, self.qq_repo).snapshot()
        after = (self.root / "runtime/dsh/qq-outbox.json").read_text(encoding="utf-8")
        self.assertEqual(before, after)
        with closing(sqlite3.connect(self.root / "runtime/dsh/weixin-state.db")) as connection, connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM delivery").fetchone()[0], 1)
            connection.execute("UPDATE delivery SET received_at = ?", (int(time.time() * 1000) - 1000,))
        self.assertLess(self.client.channel("weixin")["lastEventAgeSeconds"], 5)


if __name__ == "__main__":
    unittest.main()
