"""功能：验证运维探针使用同一份设备事实，并经终端网关派发。

实现：隔离状态来源、命令及上传，不访问设备。注册参数：无。
"""
import unittest
from unittest.mock import Mock, patch

from verification.Probes.TerminalProbe import TIANXUAN, TerminalProbe


class TerminalProbeTests(unittest.TestCase):
    """验证在线与未知状态的真实探针编排。"""

    @patch("verification.Probes.TerminalProbe.facts_client")
    def test_online_probe_uses_one_snapshot(self, facts):
        """facts 为测试替身，验证能力和两种指令参数来自同一轮探测。"""
        facts.return_value.devices.return_value = {"devices": [{
            "id": TIANXUAN, "online": True,
            "capabilities": ["coding.opencode", "file.stream", "music.play", "device.probe"],
        }]}
        probe = TerminalProbe(".")
        probe.gateway = Mock()
        probe.gateway.dispatch.return_value = {"ok": True, "exitCode": 0}
        with patch.object(probe, "_file_case"):
            records = {item.case_id: item for item in probe.run() if item.case_id != "terminal-file"}
        facts.return_value.devices.assert_called_once_with()
        self.assertTrue(records["terminal-capabilities"].ok)
        self.assertEqual(probe.gateway.dispatch.call_args.args,
                         (TIANXUAN, "cmd", {"command": "ver", "timeoutSec": 10}))
        self.assertTrue(probe.gateway.dispatch.call_args.kwargs["nested"])

    @patch("verification.Probes.TerminalProbe.facts_client")
    def test_unknown_snapshot_skips_device_commands(self, facts):
        """facts 为测试替身，验证状态不可用时没有派单。"""
        facts.return_value.devices.side_effect = RuntimeError("503")
        probe = TerminalProbe(".")
        probe.gateway = Mock()
        results = {item.case_id: item for item in probe.run()}
        self.assertIn("待确认", results["terminal-devices"].detail)
        self.assertTrue(results["terminal-probe"].skipped)
        self.assertTrue(results["terminal-file"].skipped)
        probe.gateway.dispatch.assert_not_called()
