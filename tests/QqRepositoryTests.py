"""功能：验证 QQ 状态 Worker 持久幂等、旧协议和数据库路径。
实现：临时库与真实 Worker 子进程；注册参数无，不连接真实 QQ。
"""

import tempfile
import unittest
from pathlib import Path

from microServices.McpAdapter import McpAdapter


class QqRepositoryTests(unittest.TestCase):
    """验证出站结果发送后仍能用原幂等键查到收据。"""

    def test_worker_receipt_survives_queue_removal(self):
        """无参数；跨 Worker 实例查询旧收据，避免重入队。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(__file__).resolve().parents[1]
            database = Path(temp) / "qq.db"

            def call(name, **args):
                """name 和 args 为真实 QQ 工具名及参数；返回结构化回执。"""
                adapter = McpAdapter(root, "qqstate", 15, {"SYNLOVE_QQ_STATE_DB": str(database)})
                answer = adapter.call({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                       "params": {"name": name, "arguments": args}})
                self.assertIn("structuredContent", answer["result"], answer)
                return answer["result"]["structuredContent"]

            reply = {"text": "隔离测试", "target": {"userOpenid": "fake"}, "dedupeKey": "stable-key"}
            item = call("qq_enqueue", reply=reply)["outbox"]["id"]
            self.assertTrue(call("qq_mark_sent", id=item)["updated"])
            self.assertEqual(call("qq_enqueue", reply=reply)["outbox"]["id"], item)
            self.assertEqual(call("qq_list_pending")["outbox"], [])
            self.assertTrue(database.is_file())
