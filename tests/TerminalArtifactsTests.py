"""功能：通过真实终端文件执行器验证产物下载，使用临时目录和内存管理接口。"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from terminalService.TerminalArtifacts import TerminalArtifacts
from terminalService.TerminalRepo import TerminalRepo


class TerminalArtifactsTests(unittest.TestCase):
    """覆盖主项目到终端传输实现的实际接线。"""

    def test_stream_uses_terminal_identity_from_owner_api(self):
        """无参数；流式上传需要从终端管理接口取得设备公钥与启用状态。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            gateway = Mock()
            gateway.client.return_value.request_json.return_value = {
                "device": {"publicKey": "fixture-key", "enabled": True}}
            artifacts = TerminalArtifacts(root, gateway)
            with patch.object(artifacts.terminal, "ensure_importable"), \
                    patch("terminalService.fileTransfer.StreamFileClient.StreamFileClient.from_repository") as factory:
                artifacts.open_stream()
            args = factory.call_args
            self.assertEqual(args.args, (root.resolve(),))
            self.assertEqual(args.kwargs["device_info"]("phone"),
                             {"publicKey": "fixture-key", "enabled": True})
            gateway.client.return_value.request_json.assert_called_once_with(
                "GET", "/v1/device-identity/phone")

    def test_local_artifact_requires_matching_receipt(self):
        """无参数；临时文件只在字节数与散列均匹配时交付。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, target = root / "原文件.bin", root / "回传.bin"
            data = b"sample" * 2048
            source.write_bytes(data)
            artifacts = TerminalArtifacts(root)
            artifacts.upload_file("server", source, target)
            self.assertEqual(artifacts.read_file("server", target, len(data), hashlib.sha256(data).hexdigest()), data)
            with self.assertRaisesRegex(RuntimeError, "校验失败"):
                artifacts.read_file("server", target, len(data), "0" * 64)

    def test_read_device_artifact_uses_verified_duplex_transfer(self):
        """无参数；模拟管理接口，真实读取设备文件及验散列后返回。"""
        repo = Path(__file__).resolve().parents[2] / "terminal-pc"
        if not (repo / "terminalConnection/client/TerminalFiles.py").is_file():
            self.skipTest("缺少同级终端仓库")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bridge = root / "config/terminalConnection.json"
            bridge.parent.mkdir()
            bridge.write_text(json.dumps({"repositoryRoot": str(repo)}), encoding="utf-8")
            TerminalRepo(root).ensure_importable()
            from terminalConnection.client.TerminalFiles import TerminalFiles

            source = root / "设备产物.bin"
            data = b"download verification" * 32000
            source.write_bytes(data)
            remote = TerminalFiles(root / "remote")
            client = Mock(execute_commands=None)
            client.execute_command.side_effect = lambda device, command, wait_seconds: remote.run_request(command["params"])
            gateway = Mock()
            gateway.client.return_value = client
            artifacts = TerminalArtifacts(root, gateway)
            artifacts.terminal = Mock()
            artifacts.terminal.ensure_importable.return_value = root
            with patch("terminalService.TerminalArtifacts.facts_client") as facts:
                facts.return_value.devices.return_value = {"devices": [
                    {"id": "fixture-device", "enabled": True, "online": True, "capabilities": ["file.transfer"]}]}
                result = artifacts.read_file("fixture-device", str(source), len(data), hashlib.sha256(data).hexdigest())
            client.request_json.assert_not_called()
            self.assertEqual(result, data)
            self.assertTrue(any(call.args[1]["params"]["action"] == "read"
                                for call in client.execute_command.call_args_list))

    def test_upload_resumes_by_chunks_without_loading_whole_file(self):
        """无参数；断点上传只读取未确认的源文件区间，并以完整源摘要提交。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "large.bin"
            data = b"a" * (1024 * 1024) + b"b" * (1024 * 1024) + b"c" * 17
            source.write_bytes(data)
            sent = []
            stream = Mock()

            def execute(device, action, piece=None, timeout=None):
                """device/action/piece/timeout 为流式请求；记录恢复位置、数据和提交摘要。"""
                if action["action"] == "begin":
                    return {"uploadId": action["uploadId"], "staged": 1024 * 1024}
                sent.append((action, piece))
                return {"ok": True}

            stream.execute_file.side_effect = execute
            artifacts = TerminalArtifacts(root)
            with patch.object(artifacts, "open_stream", return_value=stream), \
                    patch.object(Path, "read_bytes", side_effect=AssertionError("禁止整文件读入内存")):
                artifacts.upload_file("phone", source, "/cache/large.bin")
            writes = [(action, part) for action, part in sent if action["action"] == "write"]
            self.assertEqual(b"".join(part for _, part in writes), data[1024 * 1024:])
            self.assertEqual([action["offset"] for action, _ in writes], [1024 * 1024, 2 * 1024 * 1024])
            self.assertEqual(sent[-1][0]["sha256"], hashlib.sha256(data).hexdigest())
