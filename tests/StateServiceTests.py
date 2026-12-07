"""微信状态微服务隔离测试。覆盖 outbox、turn context、lease 的状态迁移。

测试使用临时 SQLite，不连接生产服务，不发送真实微信或 QQ 消息。
"""
import tempfile
import unittest
from pathlib import Path

from facts.weixin.StateRepository import StateRepository
from microServices.McpAdapter import McpAdapter
from state.stateService import handle


class StateServiceTests(unittest.TestCase):
    """验证微信状态服务的核心状态操作。"""

    def setUp(self):
        """无参数；为每项测试建立临时仓储。"""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repository = StateRepository(Path(temp.name) / "state.db")

    def call(self, name, **args):
        """name 与 args 为实际状态工具及参数；解出结构化回执。"""
        response = handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "state_" + name, "arguments": args}}, self.repository)
        self.assertIn("structuredContent", response["result"], response)
        return response["result"]["structuredContent"]

    def test_outbox_and_turn_context(self):
        """验证出站队列顺序、分段记录和轮次上下文。"""
        record = self.call("enqueue_outbox", input={
            "session_id": "s1", "user_id": "u1", "kind": "reply", "text": "hello", "turn": 1,
        })["outbox"]
        self.assertEqual(record["outbound_id"], "s1:1")
        self.assertEqual(self.call("next_outbox", sessionId="s1")["outbox"]["text"], "hello")
        self.assertTrue(self.call("mark_outbox_sending", outboundId="s1:1")["updated"])
        self.assertTrue(self.call("mark_outbox_part_sent", outboundId="s1:1", index=0)["updated"])
        self.assertTrue(self.call("mark_outbox_sent", outboundId="s1:1")["updated"])
        outbox = self.call("get_outbox", outboundId="s1:1")["outbox"]
        self.assertEqual(outbox["status"], "sent")
        self.assertTrue(self.call("bind_turn_context", input={
            "session_id": "s1", "turn": 1, "delivery_id": "d1", "user_id": "u1", "context_token": "ctx",
        })["updated"])
        self.assertEqual(self.call("get_turn_context", sessionId="s1", turn=1)["context"]["delivery_id"], "d1")

    def test_lease_is_single_owner(self):
        """验证同一时间只有一个租约持有者。"""
        args = {"owner_id": "o1", "pid": 1, "process_started_at": 1, "account_id": "a", "stale_ms": 30000}
        self.assertTrue(self.call("try_acquire_lease", input=args)["acquired"])
        args["owner_id"] = "o2"
        self.assertFalse(self.call("try_acquire_lease", input=args)["acquired"])
        self.assertTrue(self.call("heartbeat_lease", ownerId="o1")["updated"])
        self.assertFalse(self.call("heartbeat_lease", ownerId="o2")["updated"])
        self.call("release_lease", ownerId="o1")
        self.assertTrue(self.call("try_acquire_lease", input=args)["acquired"])

    def test_worker_uses_configured_repository(self):
        """无参数；真实 Worker 通过配置覆盖写入临时数据库，仓储读到原值。"""
        root = Path(__file__).resolve().parents[1]
        adapter = McpAdapter(root, "state", 15, {"SYNLOVE_STATE_DB": str(self.repository.database.path)})
        reply = adapter.call({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "state_set_cursor", "arguments": {"cursor": "test-worker"},
        }})
        self.assertEqual(reply.get("result", {}).get("structuredContent"), {"updated": True}, reply)
        with self.repository.session() as state:
            self.assertEqual(state.get_cursor(), "test-worker")


if __name__ == "__main__":
    unittest.main()
