"""功能：桌面插件入口的测试——动作转发到 WindowsPlugin。

注册参数：无；桩替换实现，不操作真实窗口。
"""

import tempfile
import unittest
from unittest.mock import patch

from pluginService.plugins.windows.Plugin import Plugin


class WindowsPluginTests(unittest.TestCase):
    """插件只转发，不复制桌面控制逻辑。"""

    def test_handle_forwards_action(self):
        calls = []

        class _Impl:
            def __init__(self, root):
                self.root = root

            def call(self, action, payload):
                calls.append((action, payload))
                return {"ok": True, "action": action}

        with tempfile.TemporaryDirectory() as tmp:
            plugin = Plugin(tmp)
            with patch("plugins.windows.WindowsPlugin.WindowsPlugin", _Impl):
                receipt = plugin.handle("list_windows", {"filter": "chrome"})
        self.assertTrue(receipt["ok"])
        self.assertEqual(calls, [("list_windows", {"filter": "chrome"})])

    def test_capabilities(self):
        self.assertEqual(Plugin(".").capabilities(), ["windows"])


if __name__ == "__main__":
    unittest.main()
