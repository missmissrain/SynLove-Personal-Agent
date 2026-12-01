"""功能：验证入站审计通过 StateRepository 读取微信投递状态。

实现：构造临时状态库，检查时间窗口、状态计数和失败明细，不访问真实账号。
注册参数：无；由 unittest 自动发现。
"""

import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from facts.weixin.StateRepository import StateRepository


class InboundAuditTests(unittest.TestCase):
    """审计仓储必须只读查询且保持旧报告字段。"""

    def test_audit_delivery_window(self):
        """since_ms 为时间边界时只统计窗口内记录并返回失败原因。"""
        with tempfile.TemporaryDirectory() as temp:
            repo = StateRepository(Path(temp) / "weixin-state.db")
            now = int(time.time() * 1000)
            with repo.session() as session:
                session._db.execute(
                    "INSERT INTO delivery(delivery_id,user_id,status,received_at,last_error) VALUES(?,?,?,?,?)",
                    ("old", "u", "injected", now - 100000, None))
                session._db.execute(
                    "INSERT INTO delivery(delivery_id,user_id,status,received_at,last_error) VALUES(?,?,?,?,?)",
                    ("new", "u", "failed_terminal", now - 1000, "模型超时"))
            result = repo.audit_delivery(now - 5000)
            self.assertEqual(result["total"], 1)
            self.assertEqual(result["status"], {"failed_terminal": 1})
            self.assertEqual(result["failures"][0]["delivery_id"], "new")
            self.assertEqual(result["failures"][0]["reason"], "模型超时")

    def test_missing_database_is_empty(self):
        """库不存在时审计返回空结构，不创建事实源。"""
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "missing.db"
            self.assertEqual(StateRepository(path).audit_delivery(0)["total"], 0)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
