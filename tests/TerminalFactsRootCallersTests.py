"""功能：验证终端编码、探针、文件与音乐调用方携带项目根读取 Facts。

实现：注入 Facts 客户端替身，不连接真实终端。
注册参数：无。
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pluginService.plugins.coding.CodingJobRouter import CodingJobRouter
from pluginService.plugins.music.client.RemoteMusicPlayback import RemoteMusicPlayback
from verification.Probes.TerminalProbe import TerminalProbe


class TerminalFactsRootCallersTests(unittest.TestCase):
    """终端事实调用根目录回归测试。"""

    def test_coding_router_uses_root(self):
        """验证编码设备选择携带项目根。"""
        with tempfile.TemporaryDirectory() as temp, patch("pluginService.plugins.coding.CodingJobRouter.facts_client") as factory:
            factory.return_value.devices.return_value = {"devices": [{"id": "pc", "online": False}]}
            router = object.__new__(CodingJobRouter)
            router.root = Path(temp)
            router.settings = {"primaryDevice": "pc", "fallbackLocal": True, "engine": "codex"}
            self.assertEqual(router.select_device(), "server")
            factory.assert_called_once_with(root=Path(temp))

    def test_terminal_probe_uses_root(self):
        """验证终端探针设备查询携带项目根。"""
        with tempfile.TemporaryDirectory() as temp, patch("verification.Probes.TerminalProbe.facts_client") as factory:
            factory.return_value.devices.return_value = {"devices": []}
            probe = object.__new__(TerminalProbe)
            probe.root = Path(temp)
            probe._devices()
            factory.assert_called_once_with(root=Path(temp))

    def test_music_router_uses_root(self):
        """验证音乐终端选择携带项目根。"""
        with tempfile.TemporaryDirectory() as temp, patch("pluginService.plugins.music.client.RemoteMusicPlayback.facts_client") as factory:
            factory.return_value.devices.return_value = {"devices": []}
            player = object.__new__(RemoteMusicPlayback)
            player.root = Path(temp)
            self.assertIsNone(player._pick_terminal())
            factory.assert_called_once_with(root=Path(temp))


if __name__ == "__main__":
    unittest.main()
