"""功能：验证运维探针使用同一份设备事实，并经终端网关派发。

实现：隔离状态来源、命令及上传，不访问设备。注册参数：无。
"""
import unittest
from unittest.mock import Mock, patch

from verification.Probes.TerminalProbe import ANDROID, TIANXUAN, TerminalProbe


class TerminalProbeTests(unittest.TestCase):
    """验证在线与未知状态的真实探针编排。"""

    @patch("verification.Probes.TerminalProbe.facts_client")
    def test_online_probe_uses_one_snapshot(self, facts):
        """facts 为测试替身；标准模式共用快照且不派单、不上传、不发动作通知。"""
        facts.return_value.devices.return_value = {"devices": [{
            "id": TIANXUAN, "online": True,
            "capabilities": ["coding.opencode", "file.stream", "music.play", "device.probe"],
        }]}
        probe = TerminalProbe(".")
        probe.gateway = Mock()
        probe.gateway.dispatch.return_value = {"ok": True, "exitCode": 0}
        records = {item.case_id: item for item in probe.run()}
        facts.return_value.devices.assert_called_once_with()
        self.assertTrue(records["terminal-capabilities"].ok)
        probe.gateway.dispatch.assert_not_called()
        self.assertTrue(records["terminal-file"].skipped)
        self.assertTrue(records["android-avatar"].skipped)
        self.assertTrue(records["android-notices"].skipped)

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

    @patch("verification.Probes.TerminalProbe.facts_client")
    def test_deep_exact_case_does_not_run_other_device_actions(self, facts):
        """facts 为快照替身；精确选择命令仅派一次单，pending 不算通过。"""
        facts.return_value.devices.return_value = {"devices": [{
            "id": TIANXUAN, "online": True, "capabilities": ["shell.exec"]}]}
        probe = TerminalProbe(".", deep=True)
        probe.gateway = Mock()
        probe.gateway.dispatch.return_value = {"ok": True, "pending": True, "exitCode": 0}
        records = probe.run(only="terminal-cmd")
        self.assertEqual(len(records), 1)
        self.assertFalse(records[0].ok)
        probe.gateway.dispatch.assert_called_once_with(
            TIANXUAN, "cmd", {"command": "ver", "timeoutSec": 10}, nested=True)
        facts.return_value.devices.assert_called_once_with()

    @patch("verification.Probes.TerminalProbe.facts_client")
    def test_unknown_and_missing_capability_never_dispatch(self, facts):
        """facts 为状态替身；未知在线和缺少权限均不通过、不派动作。"""
        for online, caps in ((None, ["avatar.action"]), (True, [])):
            facts.return_value.devices.return_value = {"devices": [{
                "id": ANDROID, "online": online, "capabilities": caps}]}
            probe = TerminalProbe(".", deep=True)
            probe.gateway = Mock()
            record = probe.run(only="android-avatar")[0]
            self.assertFalse(record.ok)
            self.assertTrue(record.skipped)
            probe.gateway.dispatch.assert_not_called()

    @patch("verification.Probes.TerminalProbe.facts_client")
    def test_file_probe_calls_service_interface(self, facts):
        """facts 为明确在线设备；文件验证仅经所属服务 HTTP，不直接派设备指令。"""
        facts.return_value.devices.return_value = {"devices": [{
            "id": TIANXUAN, "online": True, "capabilities": ["shell.exec", "file.stream"]}]}
        probe = TerminalProbe(".", deep=True)
        probe.gateway = Mock()
        probe.gateway.client.return_value.request_json.return_value = {"ok": True, "cleaned": True}
        self.assertTrue(probe.run(only="terminal-file")[0].ok)
        probe.gateway.client.return_value.request_json.assert_called_once_with(
            "POST", "/v1/artifacts", {"action": "probe", "device": TIANXUAN}, timeout=300)
        probe.gateway.dispatch.assert_not_called()
