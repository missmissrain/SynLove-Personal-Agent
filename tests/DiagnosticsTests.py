"""统一日志和全链路诊断测试：验证本地落盘、父子跨度、模块开关和资源采样。"""
import json
import tempfile
import unittest
from pathlib import Path

from kernel.diagnostics.LogManager import LogManager
from kernel.diagnostics.ResourceProbe import ResourceProbe
from kernel.diagnostics.TraceSpan import TraceSpan
from services.LogBus import bind, manager as get_manager


class DiagnosticsTests(unittest.TestCase):
    """验证日志模块的关键行为。"""

    def test_trace_and_resource_write_redacted_jsonl(self):
        """无参数；验证 trace/span、资源和敏感文本过滤。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config").mkdir()
            (root / "config" / "logging.json").write_text(json.dumps({"langfuse": {"enabled": False}}), encoding="utf-8")
            manager = LogManager(root, "test")
            with TraceSpan(manager, "turn", kind="turn", task_id="task-1") as root_span:
                with TraceSpan(manager, "asr", kind="transport", trace_id=root_span.trace_id, task_id="task-1"):
                    ResourceProbe(manager).finish("asr.resources", sample="safe")
                manager.emit("secret", transcript="x" * 501)
            rows = [json.loads(line) for line in (root / "runtime" / "observations.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertGreaterEqual(len(rows), 4)
            child = next(row for row in rows if row.get("name") == "asr" and row.get("phase") == "start")
            self.assertEqual(child.get("parentSpanId"), root_span.span_id)
            self.assertNotIn("transcript", next(row for row in rows if row.get("event") == "secret"))
            self.assertTrue(any(row.get("resource") for row in rows))
            manager.close()

    def test_legacy_logbus_uses_kernel_manager(self):
        """无参数；验证旧入口返回的 logger 绑定统一管理器。"""
        with tempfile.TemporaryDirectory() as folder:
            logger = bind("compat", folder)
            self.assertIsInstance(get_manager(logger), LogManager)
            get_manager(logger).close()


if __name__ == "__main__":
    unittest.main()
