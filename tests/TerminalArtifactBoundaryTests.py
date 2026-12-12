"""终端产物 HTTP 边界的隔离契约。

功能：验证编码插件的路径许可、产物摘要和客户端调用格式。
注册参数：测试使用临时项目目录与假传输，不读取真实终端凭据。
"""

import base64
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from kernel.terminal.TerminalArtifactClient import TerminalArtifactClient
from terminalService.TerminalArtifactHandler import TerminalArtifactHandler


class TerminalArtifactBoundaryTests(unittest.TestCase):
    """确认文件编排只在终端服务执行，插件只持有 HTTP 客户端。"""

    def test_upload_accepts_registered_artifacts_and_rejects_other_source(self):
        """无参数；只允许编码包与音乐插件已下载文件，拒绝其他来源。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "runtime/codexDispatch/source.zip"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"source")
            handler = TerminalArtifactHandler(root)
            handler.artifacts = Mock()
            target = str(root / "remote.zip")
            self.assertTrue(handler.handle({"action": "upload", "device": "pc",
                                            "source": str(source), "target": target})["ok"])
            handler.artifacts.upload_file.assert_called_once_with("pc", source, target)
            music = root / "runtime/kugou-downloads/fixture.mp3"
            music.parent.mkdir(parents=True)
            music.write_bytes(b"audio")
            self.assertTrue(handler.handle({"action": "upload", "device": "pc",
                                            "source": str(music), "target": target})["ok"])
            outside = root / "secret.txt"
            outside.write_text("private", encoding="utf-8")
            with self.assertRaises(ValueError):
                handler.handle({"action": "upload", "device": "pc",
                                "source": str(outside), "target": target})

    def test_read_checks_local_path_and_client_digest(self):
        """无参数；本机结果限制在作业目录，客户端再次校验摘要。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "runtime/maintenanceExecutor/codexJobs/result.txt"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"result")
            digest = hashlib.sha256(b"result").hexdigest()
            handler = TerminalArtifactHandler(root)
            handler.artifacts = Mock()
            handler.artifacts.read_file.return_value = b"result"
            reply = handler.handle({"action": "read", "device": None, "path": str(source),
                                    "size": 6, "sha256": digest})
            self.assertEqual(base64.b64decode(reply["data"]), b"result")
            gateway = Mock()
            gateway.client.return_value.request_json.return_value = reply
            client = TerminalArtifactClient(root, gateway)
            self.assertEqual(client.read_file(None, source, 6, digest), b"result")
            gateway.client.return_value.request_json.return_value = {"ok": True,
                "data": base64.b64encode(b"wrong!").decode("ascii")}
            with self.assertRaises(RuntimeError):
                client.read_file(None, source, 6, digest)


if __name__ == "__main__":
    unittest.main()
