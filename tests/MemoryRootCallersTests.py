"""功能：验证记忆服务调用方携带所属项目根。

实现：替换 MemoryClient，检查预演、复盘和探针不回到默认目录。
注册参数：无。
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class MemoryRootCallersTests(unittest.TestCase):
    """记忆客户端根目录回归。"""

    def test_usage_inference_memory_calls_use_root(self):
        """验证预演时间线和图谱查询携带 root。"""
        from rehearsal.UsageInference import UsageInference
        with tempfile.TemporaryDirectory() as temp, patch("rehearsal.UsageInference.MemoryClient") as factory:
            factory.return_value.read_entries.return_value = []
            factory.return_value.call.return_value = {"summary": ""}
            obj = UsageInference(Path(temp), {})
            obj.timeline_texts(1)
            obj.graph_text()
            self.assertEqual(factory.call_args_list[0].kwargs, {"root": Path(temp)})
            self.assertEqual(factory.call_args_list[1].kwargs, {"root": Path(temp)})

    def test_rehearsal_and_probe_use_root(self):
        """验证预演日志和记忆探针携带 root。"""
        from rehearsal.RehearsalJournal import RehearsalJournal
        from verification.Probes.MemoryProbe import MemoryProbe
        with tempfile.TemporaryDirectory() as temp, patch("rehearsal.RehearsalJournal.MemoryClient") as journal_client:
            root = Path(temp)
            journal = RehearsalJournal(root, {})
            journal_client.return_value.call.return_value = {"written": True}
            journal.append_timeline("fixture", 1)
            journal_client.assert_called_once_with(root=root)
        with patch("verification.Probes.MemoryProbe.MemoryClient") as probe_client:
            probe_client.return_value.call.side_effect = [{"nodes": [{"name": "主人"}]}, {"days": [{"date": "x"}]}]
            probe = MemoryProbe(Path(temp), None, {})
            probe._graph()
            probe._timeline()
            self.assertEqual(probe_client.call_args_list[0].kwargs, {"root": Path(temp)})
            self.assertEqual(probe_client.call_args_list[1].kwargs, {"root": Path(temp)})


if __name__ == "__main__":
    unittest.main()
