"""功能：验证主动服务时间线摘要迁移后的到期、分块和失败行为。
实现：使用隔离模型和记忆接口替身，核对真实调用参数与提交顺序。
注册参数：无；由 unittest discover 在统一回归阶段运行。
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from proactive.TimelineSummarizer import TimelineSummarizer
from proactive.TimelineSummaryService import TimelineSummaryService
from proactive.MemoryTickScheduler import MemoryTickScheduler


class TimelineSummaryTests(unittest.TestCase):
    """时间线摘要计算与记忆接口边界的回归场景。"""

    def test_due_day_written_and_active_day_skipped(self):
        """无参数；到期日写回摘要，仍在对话中的日期保持不变。"""
        memory = Mock()
        memory.admin.return_value = {"failures": {}}
        memory.call.side_effect = [
            {"days": [{"date": "2026-12-10", "last_ts": 1000},
                      {"date": "2026-12-11", "last_ts": 9999999}]},
            {"entries": [{"role": "user", "text": "早安"}]},
            {"updated": True},
        ]
        summary = Mock()
        summary.summarize.return_value = ("- 事实：早安", "provider/model")
        service = TimelineSummaryService(Path.cwd(), memory=memory, summarizer=summary, idle_hours=1)
        self.assertEqual(service.run_once(now=10000000), ["2026-12-10"])
        self.assertEqual(memory.call.call_args_list[-1].args[0], "memory_update_summary")
        self.assertEqual(memory.call.call_args_list[-1].args[1]["meta"]["model"], "provider/model")

    def test_failed_day_counts_and_next_day_continues(self):
        """无参数；单日模型失败计入记忆插件，其后的日期仍继续处理。"""
        memory = Mock()
        memory.admin.return_value = {"failures": {}}
        memory.call.side_effect = [
            {"days": [{"date": "2026-12-10", "last_ts": 1000},
                      {"date": "2026-12-09", "last_ts": 900}]},
            {"entries": []}, {"entries": []}, {"updated": True},
        ]
        summary = Mock()
        summary.summarize.side_effect = [RuntimeError("模型失联"), ("- 事实：完成", "p/m")]
        service = TimelineSummaryService(Path.cwd(), memory=memory, summarizer=summary, idle_hours=1)
        self.assertEqual(service.run_once(now=10000000), ["2026-12-09"])
        self.assertEqual(memory.admin.call_args_list[-1].args[1], "summary-state")
        self.assertEqual(memory.admin.call_args_list[-1].kwargs["params"]["failed"], True)

    def test_long_day_uses_chunks_and_final_merge(self):
        """无参数；长日按记录分块，最后一次请求合并分段结果。"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prompts"
            path.mkdir()
            (path / "TimelineSummary.md").write_text("只写事实", encoding="utf-8")
            model = Mock()
            model.infer_candidates.side_effect = [
                {"value": "一", "provider": "p", "model": "m"},
                {"value": "二", "provider": "p", "model": "m"},
                {"value": "合并", "provider": "p", "model": "m"},
            ]
            summary = TimelineSummarizer(folder, model=model, chunk_chars=1000)
            entries = [{"role": "user", "text": "甲" * 900},
                       {"role": "assistant", "text": "乙" * 900}]
            self.assertEqual(summary.summarize("2026-12-10", entries), ("合并", "p/m"))
            self.assertEqual(model.infer_candidates.call_count, 3)
            self.assertIn("各段的小结", model.infer_candidates.call_args.args[1])

    def test_memory_tick_isolates_graph_failure(self):
        """无参数；图谱失联时摘要仍执行，逐项错误进入回执。"""
        graph = Mock()
        graph.run_once.side_effect = RuntimeError("图谱失联")
        summary = Mock()
        summary.run_once.return_value = ["2026-12-10"]
        tick = MemoryTickScheduler(Path.cwd(), graph=graph, summary=summary)
        self.assertEqual(tick.run_once()["timeline"], ["2026-12-10"])
        self.assertEqual(tick.last_error["errors"], {"graph": "RuntimeError"})


if __name__ == "__main__":
    unittest.main()
