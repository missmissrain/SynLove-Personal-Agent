"""功能：验证独立视频下载入口归 video 插件所有。
实现：替身下载器写入真实临时文件，检验 MCP 动作发布附件和临时文件清理。
注册参数：无；不访问公网或启动模型。
"""

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from kernel.storage.ArtifactStore import ArtifactStore
from pluginService.plugins.video.Plugin import Plugin
from tools import downloadVideo


class VideoDownloadOwnershipTests(unittest.TestCase):
    """检查插件下载结果可领取且不泄露业务临时路径。"""

    def test_download_publishes_artifact_and_cleans_temporary_file(self):
        """无参数；假下载器写出的媒体必须成为附件，下载临时文件在返回后消失。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            files = ArtifactStore(root / "artifacts")
            calls = []

            def download(options):
                """options 为 yt-dlp 选项；返回写出真实临时媒体的上下文替身。"""
                calls.append(options)
                loader = MagicMock()

                def extract_info(url, download):
                    """url 为媒体地址，download 为下载标志；写出最终 MP3 文件。"""
                    self.assertTrue(download)
                    target = Path(options["outtmpl"]).parent / "sample.mp3"
                    target.write_bytes(b"media-payload")
                    return {"id": "sample"}

                loader.__enter__.return_value.extract_info.side_effect = extract_info
                loader.__enter__.return_value.prepare_filename.return_value = "sample.mp3"
                return loader

            fake = types.SimpleNamespace(YoutubeDL=download,
                                         utils=types.SimpleNamespace(
                                             download_range_func=lambda *_: "range"))
            with patch.dict(sys.modules, {"yt_dlp": fake}), \
                 patch("pluginService.plugins.video.VideoDownload.HttpText.validate_url"):
                result = Plugin(root, config={"artifactStore": files}).handle(
                    "download", {"url": "https://example.com/sample", "audioOnly": True,
                                 "maxSeconds": 12})
            self.assertEqual(files.resolve(result["files"][0]["id"]).read_bytes(), b"media-payload")
            self.assertEqual(result["files"][0]["name"], "sample.mp3")
            self.assertEqual(calls[0]["download_ranges"], "range")
            self.assertEqual(calls[0]["postprocessors"][0]["preferredcodec"], "mp3")
            self.assertEqual(list((root / "runtime/pluginService/videoDownloads").iterdir()), [])

    def test_cli_receives_artifact_without_local_downloader(self):
        """无参数；CLI 必须经 MCP 获取 ID、流式落盘并拒绝插件返回的越界文件名。"""
        with tempfile.TemporaryDirectory() as folder:
            key = "a" * 32 + ".mp3"
            catalog = MagicMock()
            catalog.get_service.return_value = {"baseURL": "http://127.0.0.1:8830"}
            mcp = MagicMock()
            mcp.call_tool.return_value = {"content": [{"type": "text", "text":
                                          '{"files":[{"id":"' + key + '","name":"sample.mp3"}]}'}]}
            binary = MagicMock()
            binary.request_stream.return_value = (iter((b"first", b"second")), {}, lambda: None)
            with patch.object(downloadVideo, "ServiceCatalog", return_value=catalog), \
                 patch.object(downloadVideo, "McpHttpClient", return_value=mcp), \
                 patch.object(downloadVideo, "BinaryHttpClient", return_value=binary):
                self.assertEqual(downloadVideo.main(["https://example.com/video", "--out", folder]), 0)
                self.assertEqual((Path(folder) / "sample.mp3").read_bytes(), b"firstsecond")
                self.assertEqual(mcp.call_tool.call_args.args[0], "video_download")
                mcp.call_tool.return_value = {"content": [{"type": "text", "text":
                                              '{"files":[{"id":"' + key + '","name":"../bad.mp3"}]}'}]}
                with self.assertRaisesRegex(ValueError, "文件名"):
                    downloadVideo.main(["https://example.com/video", "--out", folder])
                self.assertFalse((Path(folder).parent / "bad.mp3").exists())


if __name__ == "__main__":
    unittest.main()
