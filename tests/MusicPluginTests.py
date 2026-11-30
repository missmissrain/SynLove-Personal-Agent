"""功能：验证音乐插件公共入口和动作边界。
实现：注入假音乐业务对象，不访问酷狗、不播放音频、不发送终端指令。
注册参数：无。
"""
import unittest
from types import SimpleNamespace

from pluginService.plugins.music.Plugin import Plugin


class MusicPluginTests(unittest.TestCase):
    """音乐插件隔离测试。"""

    def test_routes_registered_actions(self):
        """合法动作交给唯一音乐业务对象。"""
        class Fake:
            def __init__(self):
                self.calls = []

            def call(self, action, payload):
                self.calls.append((action, payload))
                return {"action": action}

        fake = Fake()
        plugin = Plugin(service=fake)
        self.assertEqual(plugin.handle("status", {}), {"action": "status"})
        self.assertEqual(fake.calls, [("status", {})])

    def test_rejects_unknown_action(self):
        """未登记动作必须在调用业务对象前失败。"""
        with self.assertRaises(ValueError):
            Plugin(service=SimpleNamespace()).handle("download", {})


if __name__ == "__main__":
    unittest.main()
