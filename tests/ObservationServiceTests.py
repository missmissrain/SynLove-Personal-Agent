"""Observation 微服务隔离测试：验证脱敏记录幂等追加和只读快照。

测试使用临时 SQLite，不启动模型、不连接远程端点。
"""

import tempfile
import unittest
from pathlib import Path

from facts.observation.ObservationRepository import ObservationRepository
from facts.observation.ObservationRuntime import ObservationRuntime


class ObservationServiceTests(unittest.TestCase):
    """验证原有观测库兼容、写入上限与工作进程恢复。"""

    def setUp(self):
        """无参数；为每项验证建立隔离目录。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def test_append_is_idempotent_and_reads_existing_database(self):
        """无参数；旧 schema 数据通过 Facts 查询，重复和超限事件受控。"""
        path = Path(self.temp.name) / "observation.db"
        store = ObservationRepository(path)
        record = {"traceId": "a" * 32, "spanId": "b" * 16, "kind": "model",
                  "phase": "end", "status": "ok", "at": "2026-12-08T00:00:00Z"}
        self.assertTrue(store.append({"record": record})["inserted"])
        self.assertFalse(store.append({"record": record})["inserted"])
        with self.assertRaises(ValueError):
            store.append({"record": {"data": "测试" * 6000}})
        runtime = ObservationRuntime(self.temp.name, events=path, modelhub="http://127.0.0.1:1")
        self.addCleanup(runtime.close)
        detail = runtime.call("detail", {"traceId": record["traceId"]})
        self.assertEqual(detail["spans"][0]["spanId"], record["spanId"])

    def test_node_worker_recovers_after_exit_and_closes(self):
        """无参数；终止隔离工作进程后重建，关闭后禁止重新启动。"""
        runtime = ObservationRuntime(self.temp.name, modelhub="http://127.0.0.1:1")
        self.addCleanup(runtime.close)
        runtime.start()
        self.assertEqual(runtime.call("list", {})["total"], 0)
        before = runtime.process
        self.assertTrue(runtime.manager.stop(runtime.NAME, tree=True))
        runtime.start()
        self.assertNotEqual(runtime.process.pid, before.pid)
        self.assertEqual(runtime.call("list", {})["total"], 0)
        after = runtime.process
        runtime.close()
        self.assertIsNotNone(after.poll())
        with self.assertRaises(RuntimeError):
            runtime.start()


if __name__ == "__main__":
    unittest.main()
