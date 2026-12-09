"""功能：验证屏幕主动观察与常驻状态监视使用所属项目根读取 Facts。

实现：注入 Facts 客户端替身，覆盖设备、在场写入和监听目标读取。
注册参数：无。
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from screenInitiative.screenTerminal import ScreenTerminal
from screenInitiative.screenInitiative import ScreenInitiative
from presenceState.StateMonitor import StateMonitor


class ScreenFactsRootTests(unittest.TestCase):
    """主动观察 Facts 根目录回归测试。"""

    def test_screen_terminal_uses_root(self):
        """验证终端设备清单查询携带项目根。"""
        with tempfile.TemporaryDirectory() as temp, patch("screenInitiative.screenTerminal.facts_client") as factory:
            factory.return_value.devices.return_value = {"devices": []}
            terminal = object.__new__(ScreenTerminal)
            terminal.root = Path(temp)
            self.assertEqual(terminal.list_devices(), [])
            factory.assert_called_once_with(root=Path(temp))

    def test_screen_initiative_writes_presence_with_root(self):
        """验证主动观察保存在场结论携带项目根。"""
        with tempfile.TemporaryDirectory() as temp, patch("screenInitiative.screenInitiative.facts_client") as factory:
            initiative = object.__new__(ScreenInitiative)
            initiative.root = Path(temp)
            initiative.save_presence({"state": "unknown"})
            factory.assert_called_once_with(root=Path(temp))

    def test_state_monitor_reads_listening_with_root(self):
        """验证常驻状态监视读取监听目标携带项目根。"""
        with tempfile.TemporaryDirectory() as temp, patch("presenceState.StateMonitor.facts_client") as factory:
            factory.return_value.listening.return_value = {"target": "pc"}
            monitor = object.__new__(StateMonitor)
            monitor.root = Path(temp)
            self.assertEqual(monitor._listen_target(), "pc")
            factory.assert_called_once_with(root=Path(temp))


if __name__ == "__main__":
    unittest.main()
