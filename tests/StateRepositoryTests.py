"""功能：状态库仓储门面的契约测试——游标、元数据、会话路由与 schema 幂等。

注册参数：无；使用临时库，不触碰生产 weixin-state.db。
"""

import tempfile
import unittest
from pathlib import Path

from state.StateRepository import StateRepository


class StateRepositoryTests(unittest.TestCase):
    """新代码只经仓储读写状态库。"""

    def _repo(self):
        """返回指向临时库的仓储实例。"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return StateRepository(Path(tmp.name) / "state.sqlite")

    def test_schema_is_idempotent(self):
        repo = self._repo()
        self.assertTrue(repo.schema())
        self.assertTrue(repo.schema())

    def test_cursor_roundtrip(self):
        repo = self._repo()
        repo.schema()
        repo.set_cursor("cursor-1")
        self.assertEqual(repo.cursor(), "cursor-1")

    def test_meta_roundtrip(self):
        repo = self._repo()
        repo.schema()
        repo.set_meta("k", "v")
        self.assertEqual(repo.meta("k"), "v")
        self.assertIsNone(repo.meta("missing"))

    def test_session_roundtrip(self):
        repo = self._repo()
        repo.schema()
        repo.set_session("user-1", "session-9")
        self.assertEqual(repo.session_for("user-1"), "session-9")

    def test_lease_lifecycle(self):
        repo = self._repo()
        repo.schema()
        value = {"ownerId": "owner-1", "pid": 1, "accountId": "acc", "processStartedAt": 0}
        self.assertTrue(repo.acquire_lease(value))
        self.assertIsNotNone(repo.lease())
        repo.release_lease("owner-1")


if __name__ == "__main__":
    unittest.main()
