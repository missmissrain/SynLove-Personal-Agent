"""功能：验证视频插件入口的参数、报告路径和失败回执。
实现：注入假进程执行器，不下载视频、不启动 FFmpeg/ASR/VLM。
注册参数：无；测试使用临时项目根。
"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from pluginService.plugins.video.Plugin import Plugin


class VideoPluginTests(unittest.TestCase):
    """视频插件隔离回归。"""

    def test_digest_uses_shared_executor_and_validates_report(self):
        """成功结果必须来自 runtime/reports 下的报告。"""
        with tempfile.TemporaryDirectory() as root:
            reports = Path(root) / "runtime" / "reports"
            reports.mkdir(parents=True)
            report = reports / "demo.md"
            report.write_text("# demo", encoding="utf-8")

            class FakeExecutor:
                def __init__(self):
                    self.command = None

                def run(self, command, cwd, timeout):
                    self.command = command
                    return SimpleNamespace(returncode=0, stdout=("摘要：测试\n报表：" + str(report)).encode(), stderr=b"")

            fake = FakeExecutor()
            result = Plugin(root, fake).handle("digest", {"pathOrUrl": "demo.mp4", "frames": 3})
            self.assertEqual(result["report"], str(report.resolve()))
            self.assertIn("--file", fake.command)
            self.assertIn("--frames", fake.command)

    def test_invalid_input_and_external_report_fail(self):
        """空输入、外部报告和非零进程必须显式失败。"""
        with tempfile.TemporaryDirectory() as root:
            plugin = Plugin(root, SimpleNamespace(run=lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout=b"", stderr=b"bad")))
            with self.assertRaises(ValueError):
                plugin.handle("digest", {})
            with self.assertRaises(RuntimeError):
                plugin.handle("digest", {"pathOrUrl": "x.mp4"})
            class External:
                def run(self, *args, **kwargs):
                    return SimpleNamespace(returncode=0, stdout="报表：C:/outside.md".encode(), stderr=b"")
            with self.assertRaises(RuntimeError):
                Plugin(root, External()).handle("digest", {"pathOrUrl": "x.mp4"})


if __name__ == "__main__":
    unittest.main()
