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


if __name__ == "__main__":
    unittest.main()
