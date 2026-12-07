"""Observation 微服务隔离测试：验证脱敏记录幂等追加和只读快照。

测试使用临时 SQLite，不启动模型、不连接远程端点。
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from microServices.McpAdapter import McpAdapter


class ObservationServiceTests(unittest.TestCase):
    """观测服务最小回归。"""

    def setUp(self):
        """创建临时数据库并加载服务模块。"""
        self.temp = tempfile.TemporaryDirectory()
        os.environ["SYNLOVE_OBSERVATION_DB"] = str(Path(self.temp.name) / "observation.db")
        import importlib
        from facts.observation import ObservationRpc
        self.service = importlib.reload(ObservationRpc)

    def tearDown(self):
        """清理临时目录和环境变量。"""
        os.environ.pop("SYNLOVE_OBSERVATION_DB", None)
        self.temp.cleanup()

    def call(self, name, arguments):
        """调用一个观测工具并返回结构化结果。"""
        response = self.service.handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        })
        result = response["result"]
        self.assertFalse(result.get("isError"), result)
        return result["structuredContent"]

    def test_append_is_idempotent(self):
        """同一脱敏记录重复提交只保存一次。"""
        record = {"traceId": "t1", "kind": "model", "phase": "start", "at": "2026-10-31T00:00:00Z"}
        self.assertTrue(self.call("observation_append", {"record": record})["inserted"])
        self.assertFalse(self.call("observation_append", {"record": record})["inserted"])
        self.assertEqual(self.call("observation_snapshot", {})["count"], 1)
        self.assertEqual(len(self.call("observation_recent", {"limit": 10})["records"]), 1)

    def test_worker_uses_existing_database_and_rejects_oversized_records(self):
        """无参数；真实 Worker 读到已有观测，拒绝超限记录且数据库保持原样。"""
        record = {"eventId": "old-event", "kind": "tool", "at": "2026-11-30T00:00:00Z"}
        self.call("observation_append", {"record": record})
        root = Path(__file__).resolve().parents[1]
        env = {"SYNLOVE_OBSERVATION_DB": str(Path(self.temp.name) / "observation.db")}

        def worker_call(name, args):
            """name、args 为观测工具及参数；使用独立 Worker 执行。"""
            return McpAdapter(root, "observation", 15, env).call({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": name, "arguments": args},
            })["result"]

        self.assertEqual(worker_call("observation_recent", {})["structuredContent"], {"records": [record]})
        self.assertTrue(worker_call("observation_append", {"record": {"data": "测试" * 3000}})["isError"])
        self.assertEqual(self.call("observation_snapshot", {}), {"count": 1, "latest": record["at"]})


if __name__ == "__main__":
    unittest.main()
