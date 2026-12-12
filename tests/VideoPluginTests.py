"""功能：验证视频插件的公开输入和隔离 Worker 报表边界，使用临时目录和替身。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from kernel.storage.ArtifactStore import ArtifactStore
from pluginService.plugins.video.Plugin import Plugin


class VideoPluginTests(unittest.TestCase):
    """不启动真实外部模型，验证视频输入与输出边界。"""

    def test_public_mcp_rejects_server_path(self):
        """无参数；公开入口拒绝任意本地路径，且无需启动服务。"""
        with patch.dict(os.environ, {"SYNLOVE_SERVICE_WORKER": "0"}):
            with self.assertRaisesRegex(ValueError, "artifact"):
                Plugin().handle("digest", {"pathOrUrl": "C:/outside.mp4"})

    def test_worker_rejects_missing_and_external_reports(self):
        """无参数；只接受实际存在且位于配置目录内的报表。"""
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"SYNLOVE_SERVICE_WORKER": "1"}):
            allowed = Path(root) / "reports"
            allowed.mkdir()
            good, outside = allowed / "report.md", Path(root) / "outside.md"
            outside.write_text("# 外部", encoding="utf-8")
            fake = Mock(report_dir=allowed)
            files = ArtifactStore(Path(root) / "artifacts")
            input_path = Path(root) / "input.mp4"
            input_path.write_bytes(b"fixture-video")
            key = files.publish(input_path, root)
            plugin = Plugin(root, fake, {"artifactStore": files})
            args = {"pathOrUrl": "artifact:" + key, "frames": 2}
            for path in (good, outside):
                fake.run.return_value = (path, "摘要")
                with self.assertRaisesRegex(RuntimeError, "报表"):
                    plugin.handle("digest", args)
            good.write_text("# 报表", encoding="utf-8")
            fake.run.return_value = (good, "摘要")
            result = plugin.handle("digest", args)
            self.assertEqual(result["artifacts"][0]["name"], "report.zip")
            self.assertTrue(files.resolve(result["artifacts"][0]["id"]).is_file())
            fake.run.assert_called_with(str(files.resolve(key)), frames=2, language=None)
