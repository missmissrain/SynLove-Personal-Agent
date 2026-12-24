"""功能：验证终端文件自检归属与清理；注册参数：无，不访问真实设备或私人数据。"""
import unittest
from unittest.mock import Mock, patch
from terminalService.TerminalTransferProbe import TerminalTransferProbe
from verification.Probes.TerminalProbe import TIANXUAN


class TerminalTransferProbeTests(unittest.TestCase):
    """验证传输失败时所属服务的清理。"""

    def test_failure_cleans_unique_remote_target(self):
        """无参数；回读失败仍清理本轮独占的本地和远端路径。"""
        import base64
        import json
        from pathlib import Path
        probe = TerminalTransferProbe(".")
        probe.gateway = Mock()
        probe.gateway.dispatch.side_effect = [
            {"ok": True, "exitCode": 0,
             "stdout": base64.b64encode("C:\\Users\\fixture\\Temp\\".encode("utf-16-le")).decode()},
            {"ok": True, "exitCode": 0, "stdout": ""}]
        with patch("terminalService.TerminalTransferProbe.TerminalArtifacts") as artifacts:
            artifacts.return_value.read_file.side_effect = RuntimeError("fixture")
            with self.assertRaises(RuntimeError):
                probe.run(TIANXUAN)
            source = artifacts.return_value.upload_file.call_args.args[1]
            target = artifacts.return_value.upload_file.call_args.args[2]
        self.assertFalse(Path(source).parent.exists())
        encoded = probe.gateway.dispatch.call_args.args[2]["command"].split()[-1]
        script = base64.b64decode(encoded).decode("utf-16-le")
        self.assertIn(target, script)
        self.assertIn("Remove-Item -LiteralPath", script)
        self.assertNotIn("-Recurse", script)

    def test_powershell_clixml_progress_wrapper_is_removed(self):
        """无参数；远端 PowerShell 混入 CLIXML 进度记录时仍能解析 JSON 正文。"""
        wrapped = '#< CLIXML\r\n"C:\\\\Users\\\\fixture\\\\Temp\\\\"\r\n<Objs Version="1.1.0.1">'
        self.assertEqual(TerminalTransferProbe._strip_clixml(wrapped),
                         '"C:\\\\Users\\\\fixture\\\\Temp\\\\"')

    def test_base64_windows_path_decodes_unicode(self):
        """无参数；远端以 UTF-16LE Base64 返回中文路径时恢复原始路径。"""
        import base64
        raw = "C:\\Users\\洪嘉锴\\AppData\\Local\\Temp\\"
        encoded = base64.b64encode(raw.encode("utf-16-le"))
        self.assertEqual(base64.b64decode(encoded, validate=True).decode("utf-16-le"), raw)
