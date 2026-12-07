"""功能：验证 Core 任务库只读仓储的查询契约。

实现：在临时数据库创建最小 agentTasks 表，确认按 delivery 查找和近期请求查询正确，
并确认仓储不会写入或创建业务表。
注册参数：无；测试由 unittest discover 发现。
"""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from coreService.storage.TaskStoreRepository import TaskStoreRepository


class TaskStoreRepositoryTests(unittest.TestCase):
    """验证只读任务查询不会越权修改 Core 数据。"""

    def setUp(self):
        """创建带最小任务表的临时 Core 数据库。"""
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "taskStore.sqlite"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE agentTasks(id TEXT, state TEXT, origin TEXT, request TEXT, created INTEGER, result TEXT, error TEXT, notice TEXT, updated INTEGER, progress TEXT)")
            db.executemany("INSERT INTO agentTasks VALUES(?,?,?,?,?,?,?,?,?,?)", [
                ("old", "succeeded", "delivery:abc", "旧任务", 100, "", "", "", 100, ""),
                ("new", "running", "delivery:abc", "新任务", 200, "", "", "", 200, ""),
                ("other", "queued", "delivery:xyz", "另一个", 300, "", "", "", 300, ""),
            ])

    def tearDown(self):
        """删除临时数据库。"""
        self.temp.cleanup()

    def test_find_by_origin_returns_latest(self):
        """同一 delivery 应返回按 created 倒序的最新任务。"""
        repo = TaskStoreRepository(self.path)
        self.assertEqual(repo.find_by_origin("abc"), ("new", "running"))
        self.assertIsNone(repo.find_by_origin("missing"))

    def test_recent_requests_is_bounded_and_read_only(self):
        """近期请求查询返回稳定字段且不会新增表或写入任务。"""
        repo = TaskStoreRepository(self.path)
        self.assertEqual(repo.recent_requests(150, limit=1), [(300, "delivery:xyz", "另一个")])
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM agentTasks").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0], 1)

    def test_active_count_reads_core_states(self):
        """忙闲探针只统计 Core 定义的活动状态。"""
        self.assertEqual(TaskStoreRepository(self.path).active_count(), 2)

    def test_updated_between_returns_review_summary(self):
        """时间窗口查询返回技能复盘所需的有界摘要字段。"""
        rows = TaskStoreRepository(self.path).updated_between(150, 250)
        self.assertEqual([row["id"] for row in rows], ["new"])
        self.assertIn("request", rows[0])


if __name__ == "__main__":
    unittest.main()
