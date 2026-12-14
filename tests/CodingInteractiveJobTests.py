"""功能：验证微信编码任务经插件进程管理器启动、查询和取消。
实现：临时目录中运行短命 Python 子进程，不访问真实编码模型或生产配置。
注册参数：无；统一回归阶段由 unittest discover 执行。
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from pluginService.plugins.coding.CodingInteractiveJob import CodingInteractiveJob


class CodingInteractiveJobTests(unittest.TestCase):
    """异步任务只提交一次并持久保存终态。"""

    def setUp(self):
        """无参数；创建隔离状态根和假命令构造器。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.executor = Mock()
        self.executor._environment.return_value = dict(os.environ)
        self.job = CodingInteractiveJob(self.root, self.executor)

    def _terminal(self, ident, timeout=5):
        """ident/timeout 为目标任务和最大等待秒数；取得已保存的终态。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = self.job.status(ident)
            if state["state"] not in ("starting", "running"):
                return state
            time.sleep(0.05)
        self.fail("编码任务没有在时限内结束")

    def test_done_is_persisted_and_duplicate_id_is_not_replayed(self):
        """无参数；真实子进程结束后返回文本，重复提交同 ID 不再启动。"""
        self.executor.build_command.return_value = ([sys.executable, "-c", "print('完成', flush=True)"], str(self.root))
        ident = "a" * 32
        first = self.job.start("opencode", {"jobId": ident, "workspace": "test", "prompt": "task"})
        self.assertEqual(first["jobId"], ident)
        state = self._terminal(ident)
        self.assertEqual(state["state"], "done")
        self.assertIn("完成", state["text"])
        self.assertEqual(self.job.start("opencode", {"jobId": ident})["state"], "done")
        self.executor.build_command.assert_called_once()

    def test_codex_zero_exit_with_failed_tools_reports_failed(self):
        """无参数；Codex 回合结束但所有工具均失败时保留退出码并报告任务失败。"""
        events = [
            {"type": "item.completed", "item": {"type": "file_change", "status": "failed"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "文件写入失败"}},
            {"type": "turn.completed"},
        ]
        raw = "\n".join(json.dumps(event) for event in events)
        self.executor.build_command.return_value = (
            [sys.executable, "-X", "utf8", "-c", "import sys;print(sys.argv[1])", raw],
            str(self.root),
        )
        ident = "c" * 32
        self.job.start("codex", {"jobId": ident})
        result = self._terminal(ident)
        self.assertEqual(result["state"], "failed")
        self.assertFalse(result["ok"])
        self.assertEqual(result["exitCode"], 0)
        self.assertIn("均未成功", result["error"])

    def test_cancel_terminates_only_original_job(self):
        """无参数；取消长任务后保留 cancelled 回执，不由监视线程改写为失败。"""
        self.executor.build_command.return_value = ([sys.executable, "-c", "import time; time.sleep(10)"], str(self.root))
        ident = "b" * 32
        self.job.start("codex", {"jobId": ident, "workspace": "test", "prompt": "task"})
        self.assertEqual(self.job.cancel(ident, "codex")["state"], "cancelled")
        self.assertEqual(self._terminal(ident)["state"], "cancelled")
        with self.assertRaisesRegex(ValueError, "引擎"):
            self.job.cancel(ident, "opencode")
