"""功能：验证主动音频与监听路由使用所属项目根读取 Facts。

实现：注入 Facts 客户端替身，检查 presence/listening 的 root 参数。
注册参数：无。
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from proactive.AudioRouteService import AudioRouteService
from proactive.ListeningRouteService import ListeningRouteService


class ProactiveFactsRootTests(unittest.TestCase):
    """主动路由事实根目录回归测试。"""

    def test_audio_presence_uses_root(self):
        """验证音频路由读取在场事实时携带项目根。"""
        with tempfile.TemporaryDirectory() as temp, patch("proactive.AudioRouteService.facts_client") as factory:
            factory.return_value.presence.return_value = {"updatedAt": 0}
            service = AudioRouteService(Path(temp), publisher=object())
            service.read_presence()
            factory.assert_called_once_with(root=Path(temp))

    def test_listening_state_uses_root(self):
        """验证监听路由读写待命事实时携带项目根。"""
        with tempfile.TemporaryDirectory() as temp, patch("proactive.ListeningRouteService.facts_client") as factory:
            service = ListeningRouteService(Path(temp), object())
            service._read()
            service._write({"state": "stopped"})
            self.assertEqual(factory.call_count, 2)
            self.assertTrue(all(call.kwargs == {"root": Path(temp)} for call in factory.call_args_list))


if __name__ == "__main__":
    unittest.main()
