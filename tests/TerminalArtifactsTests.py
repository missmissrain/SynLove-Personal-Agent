"""功能：通过真实终端文件执行器验证产物下载，使用临时目录和内存管理接口。"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from files.TerminalArtifacts import TerminalArtifacts
from services.TerminalRepo import TerminalRepo


class TerminalArtifactsTests(unittest.TestCase):
    """覆盖主项目到终端传输实现的实际接线。"""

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
            with patch("files.TerminalArtifacts.facts_client") as facts:
                facts.return_value.devices.return_value = {"devices": [
                    {"id": "fixture-device", "enabled": True, "online": True, "capabilities": ["file.transfer"]}]}
                result = artifacts.read_file("fixture-device", str(source), len(data), hashlib.sha256(data).hexdigest())
            client.request_json.assert_not_called()
            self.assertEqual(result, data)
            self.assertTrue(any(call.args[1]["params"]["action"] == "read"
                                for call in client.execute_command.call_args_list))
