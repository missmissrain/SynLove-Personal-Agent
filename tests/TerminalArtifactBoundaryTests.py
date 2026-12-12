"""终端产物 HTTP 边界的隔离契约。

功能：验证编码插件的路径许可、产物摘要和客户端调用格式。
注册参数：测试使用临时项目目录与假传输，不读取真实终端凭据。
"""

import base64
import hashlib
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from kernel.terminal.TerminalArtifactClient import TerminalArtifactClient
from terminalService.TerminalArtifactHandler import TerminalArtifactHandler
from terminalService.fleetService.TerminalAdminHandler import TerminalAdminHandler
from kernel.terminal.TerminalGateway import TerminalGateway
from kernel.transport.HttpJson import JsonHttpClient


class TerminalArtifactBoundaryTests(unittest.TestCase):
    """确认文件编排只在终端服务执行，插件只持有 HTTP 客户端。"""

    def test_probe_runs_inside_owner_without_expanding_upload_sources(self):
        """无参数；文件自检由终端服务执行，设备缺失或本机目标明确拒绝。"""
        with tempfile.TemporaryDirectory() as folder:
            handler = TerminalArtifactHandler(folder)
            with patch("terminalService.TerminalArtifactHandler.TerminalTransferProbe") as probe:
                probe.return_value.run.return_value = {"ok": True, "cleaned": True}
                self.assertTrue(handler.handle({"action": "probe", "device": "pc"})["ok"])
                probe.return_value.run.assert_called_once_with("pc")
            for device in (None, "server", ""):
                with self.assertRaises(ValueError):
                    handler.handle({"action": "probe", "device": device})

    def test_probe_real_http_auth_and_owner_dispatch(self):
        """无参数；共享客户端经真实鉴权路由请求所属服务，缺凭据不能触发文件验证。"""
        with tempfile.TemporaryDirectory() as folder:
            server = ThreadingHTTPServer(("127.0.0.1", 0), TerminalAdminHandler)
            server.token, server.manager = "probe-fixture", Mock()
            server.artifacts = TerminalArtifactHandler(folder)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = "http://127.0.0.1:%d" % server.server_port
                with patch("terminalService.TerminalArtifactHandler.TerminalTransferProbe") as probe:
                    probe.return_value.run.return_value = {"ok": True, "cleaned": True}
                    gateway = TerminalGateway(folder, client=JsonHttpClient(base, token=server.token))
                    self.assertTrue(TerminalArtifactClient(folder, gateway).probe_transfer("pc")["ok"])
                    probe.return_value.run.assert_called_once_with("pc")
                    with self.assertRaises(OSError):
                        TerminalArtifactClient(folder, TerminalGateway(folder,
                            client=JsonHttpClient(base))).probe_transfer("pc")
                    probe.return_value.run.assert_called_once_with("pc")
            finally:
                server.shutdown()
                thread.join(5)
                server.server_close()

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
