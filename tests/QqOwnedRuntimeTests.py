"""功能：验证没有Core时Channels仍能持久发送QQ通知及处理确认失败重试。
实现：真实Facts HTTP/SQLite、Node协议子进程和假平台HTTP；无Harness、QQ外网或实际用户消息。
注册参数：使用PATH Node；本批只编码，统一测试阶段执行。
"""
import json
import threading
import time
import unittest
import uuid
from unittest.mock import patch

from QqProtocolFixture import QqProtocolFixture
from channels.NotificationPuller import NotificationPuller
from channels.connectors.ConnectorProcess import ConnectorProcess
from facts.FactsService import FactsService
from facts.NotificationClient import NotificationClient
from facts.notifications.NotificationApi import NotificationApi
from facts.qq.QqChannelFact import QqChannelFact
from facts.qq.QqRepository import QqRepository


class QqOwnedRuntimeTests(unittest.TestCase):
    """真实闭环验证平台队列和后台通知不再依赖Core或跨服务收件箱文件。"""

    def setUp(self):
        """无参数；启动独占假平台和真实Facts宿主，所有地址均为随机本机端口。"""
        self.fixture = QqProtocolFixture()
        self.fixture.__enter__()
        self.addCleanup(self.fixture.__exit__, None, None, None)
        self.root = self.fixture.root
        self.repository = QqRepository(self.root / "qq-state.sqlite")
        self.facts = FactsService(self.root, port=0,
            channel_facts={"qq": QqChannelFact(self.root, self.repository)},
            notifications=NotificationApi(self.root, config={"notificationDatabasePath": "notifications.sqlite"}))
        self.thread = threading.Thread(target=self.facts.serve_forever, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 5
        while self.facts.server is None and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertIsNotNone(self.facts.server)
        self.addCleanup(self.close_services)
        config = json.loads(self.fixture.catalog.read_text(encoding="utf-8"))
        config["services"]["facts"]["baseURL"] = "http://127.0.0.1:%d/v1" % self.facts.server.server_port
        self.fixture.catalog.write_text(json.dumps(config), encoding="utf-8")
        (self.root / "config/channelTargets.json").write_text(
            '{"qq":{"userOpenid":"fixture-user"}}', encoding="utf-8")
        self.notifications = NotificationClient(self.root)
        self.fixture.actor.start_runtime()

    def close_services(self):
        """无参数；先结束所属协议进程，再关闭Facts并等待HTTP线程退出。"""
        self.fixture.actor.close()
        self.facts.server.shutdown()
        self.facts.server.server_close()
        self.thread.join(5)

    def wait_sent(self, ident):
        """ident为QQ出站记录；有界等待真实持久回执，超时保留具体未完成断言。"""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            value = self.repository.get({"id": ident})["delivery"]
            if value["status"] == "sent":
                return
            time.sleep(.05)
        self.fail("Channels未在期限内完成独立QQ发送")

    def test_core_absent_queue_is_delivered_by_channels(self):
        """真实Node经Facts持久入队及发送；没有Core会话、模型配置或通知文件消费者。"""
        reply = self.fixture.actor.call("qq.enqueue", {"reply": {"text": "隔离出站",
            "target": {"userOpenid": "fixture-user"}, "dedupeKey": "owned-test"}}, uuid.uuid4().hex)
        self.assertTrue(reply["ok"])
        self.wait_sent(reply["value"]["id"])
        sends = [row for row in self.fixture.requests if row[0].endswith("/messages")]
        self.assertEqual(len(sends), 1)
        self.assertEqual(sends[0][1]["content"], "隔离出站")
        self.assertFalse((self.root / "home/backendNotifications").exists())

    def test_graceful_restart_releases_platform_lease(self):
        """关闭协议实例后租约真实释放；新进程不等待旧30秒失效窗口即可继续发送。"""
        first = self.fixture.actor.call("qq.enqueue", {"reply": {"text": "隔离重启前",
            "target": {"userOpenid": "fixture-user"}, "dedupeKey": "before-restart"}}, uuid.uuid4().hex)
        self.wait_sent(first["value"]["id"])
        self.assertIsNotNone(self.repository.get_lease({})["lease"])
        self.fixture.actor.close()
        self.assertIsNone(self.repository.get_lease({})["lease"])
        self.fixture.actor = ConnectorProcess.for_root(self.root)
        second = self.fixture.actor.call("qq.enqueue", {"reply": {"text": "隔离重启后",
            "target": {"userOpenid": "fixture-user"}, "dedupeKey": "after-restart"}}, uuid.uuid4().hex)
        self.wait_sent(second["value"]["id"])
        self.assertEqual(sum(row[0].endswith("/messages") for row in self.fixture.requests), 2)

    def test_ack_failure_reuses_persistent_outbox_without_resending(self):
        """真实通知确认失败后重跑；沿同一幂等键返回原出站ID，不重复平台投递。"""
        ident = self.notifications.enqueue("隔离后台通知", "owned-notification")
        puller = NotificationPuller(self.root, notifications=self.notifications)
        with patch.object(self.notifications, "acknowledge", side_effect=OSError("fixture offline")):
            result = puller.pull_results()
        self.assertEqual(result["accepted"], 0)
        self.assertEqual(len(self.notifications.pending()), 1)
        self.assertEqual(puller.pull_results(), {"accepted": 1, "errors": []})
        queued = self.fixture.actor.call("qq.enqueue", {"reply": {"text": "隔离后台通知",
            "target": {"userOpenid": "fixture-user"}, "dedupeKey": "backend-" + ident}}, uuid.uuid4().hex)
        self.wait_sent(queued["value"]["id"])
        self.assertEqual(self.notifications.pending(), [])
        self.assertEqual(sum(row[0].endswith("/messages") for row in self.fixture.requests), 1)
