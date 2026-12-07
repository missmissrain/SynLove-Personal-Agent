"""功能：状态库仓储门面的契约测试——游标、元数据、会话路由与 schema 幂等。

注册参数：无；使用临时库，不触碰生产 weixin-state.db。
"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from facts.weixin.StateRepository import StateRepository


class StateRepositoryTests(unittest.TestCase):
    """新代码只经仓储读写状态库。"""

    def _repo(self):
        """返回指向临时库的仓储实例。"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return StateRepository(Path(tmp.name) / "state.sqlite")

    def test_legacy_route_import_is_atomic_and_once(self):
        """旧 JSON 导入保留游标和已处理记录，损坏时回滚。"""
        repo = self._repo()
        legacy = repo.database.path.with_suffix(".json")
        legacy.write_text('{"sessions":{"u":"s"},"cursor":"old","deliveries":[1]}', encoding="utf-8")
        with self.assertRaises(ValueError):
            repo.import_legacy_routes(legacy)
        legacy.write_text('{"sessions":{"u":"s"},"cursor":"old","deliveries":["d"]}', encoding="utf-8")
        self.assertTrue(repo.import_legacy_routes(legacy))
        self.assertFalse(repo.import_legacy_routes(legacy))
        with repo.session() as state:
            self.assertEqual(state.get_cursor(), "old")
            self.assertEqual(state.get_session("u"), "s")
            self.assertEqual(state.get_delivery("d")["status"], "injected")
        self.assertEqual(len(list(legacy.parent.glob("*.migrated-*"))), 1)

    def test_schema_is_idempotent(self):
        """无参数；反复初始化不清除旧库中已持久化的路由。"""
        repo = self._repo()
        with sqlite3.connect(str(repo.database.path)) as db:
            db.executescript("CREATE TABLE route (user_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, "
                             "updated_at INTEGER NOT NULL);"
                             "INSERT INTO route VALUES ('old-user', 'old-session', 1);")
        db.close()
        for _ in range(2):
            with repo.session() as state:
                self.assertEqual(state.get_session("old-user"), "old-session")

    def test_cursor_roundtrip(self):
        """无参数；游标在显式事务写入后可跨连接读取。"""
        repo = self._repo()
        with repo.session() as state:
            state.set_cursor("cursor-1")
        with repo.session() as state:
            self.assertEqual(state.get_cursor(), "cursor-1")

    def test_meta_roundtrip(self):
        """无参数；自动提交写入的元数据可跨连接读取，缺项保持空值。"""
        repo = self._repo()
        with repo.session() as state:
            state.set_meta("k", "v")
        with repo.session() as state:
            self.assertEqual(state.get_meta("k"), "v")
            self.assertIsNone(state.get_meta("missing"))

    def test_session_roundtrip(self):
        """无参数；写入会话路由并验证跨连接保持。"""
        repo = self._repo()
        with repo.session() as state:
            state.set_session("user-1", "session-9")
        with repo.session() as state:
            self.assertEqual(state.get_session("user-1"), "session-9")

    def test_lease_lifecycle(self):
        """无参数；新库没有虚构的消费者租约。"""
        with self._repo().session() as state:
            self.assertIsNone(state.get_lease())

    def test_guard_recovery_queries_are_transactional(self):
        """无参数；巡检用的卡住投递和出箱恢复在仓储事务内完成。"""
        repo = self._repo()
        with repo.session() as state:
            state._db.execute(
                "INSERT INTO delivery(delivery_id,user_id,status,received_at,last_error) VALUES(?,?,?,?,?)",
                ("stuck", "u", "routing", 1, None))
            state._db.execute(
                "INSERT INTO outbox(outbound_id,session_id,user_id,sequence,kind,text,client_id,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)", ("out", "s", "u", 1, "text", "hi", "c", "sending", 1))
        released = repo.release_stuck_deliveries(2, "guard retry")
        self.assertEqual(released[0]["delivery_id"], "stuck")
        changed = repo.reset_outbox(2, 0)
        self.assertEqual(changed, {"changed": 1, "dropped": 0})
        health = repo.outbound_health(1000)
        self.assertEqual(health["inbound"], 0)

    def test_recent_delivery_and_latest_injected(self):
        """无参数；健康检查读取最近投递，不泄露正文。"""
        repo = self._repo()
        with repo.session() as state:
            state._db.execute(
                "INSERT INTO delivery(delivery_id,user_id,status,received_at,injected_at,last_error) VALUES(?,?,?,?,?,?)",
                ("ok", "u", "injected", 10, 12, None))
        self.assertEqual(repo.latest_injected_at(), 12)
        self.assertEqual(repo.recent_deliveries(0)[0]["delivery_id"], "ok")

    def test_recovery_failure_queries_and_clear(self):
        """无参数；链路自愈读取失败摘要并可只统计或删除非终态。"""
        repo = self._repo()
        with repo.session() as state:
            state._db.execute(
                "INSERT INTO delivery(delivery_id,user_id,status,received_at,last_error) VALUES(?,?,?,?,?)",
                ("bad", "u", "failed_terminal", 10, "boom"))
            state._db.execute(
                "INSERT INTO delivery(delivery_id,user_id,status,received_at) VALUES(?,?,?,?)",
                ("pending", "u", "routing", 10))
        failures = repo.recent_failures(0)
        self.assertEqual(failures[0]["key"], "delivery:bad")
        counts = repo.clear_nonterminal(("failed_terminal",), delete=False)
        self.assertEqual(counts["delivery"], 1)
        self.assertEqual(repo.clear_nonterminal(("failed_terminal",))["delivery"], 1)

    def test_debug_reset_preserves_explicit_dry_run(self):
        """无参数；调试清理先返回计数，dry-run 不删除，显式执行才清空。"""
        repo = self._repo()
        with repo.session() as state:
            state._db.execute("INSERT INTO route(user_id,session_id,updated_at) VALUES(?,?,?)", ("u", "s", 1))
        self.assertEqual(repo.reset_debug_state(delete=False)["route"], 1)
        self.assertEqual(repo.reset_debug_state(delete=True)["route"], 1)
        self.assertEqual(repo.reset_debug_state(delete=False)["route"], 0)


if __name__ == "__main__":
    unittest.main()
