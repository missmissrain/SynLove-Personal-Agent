"""功能：插件服务应用层测试——目录、分发、禁用与异常归一。

注册参数：无；使用临时插件目录，不加载真实插件。
"""

import json
import tempfile
import unittest
from pathlib import Path

from pluginService.service.PluginServiceApp import PluginServiceApp


def _plugin(root, name, body="", enabled=True):
    """root 为插件根；name 为插件名；body 为 Plugin.py 正文。"""
    folder = Path(root) / "plugins" / name
    folder.mkdir(parents=True)
    (folder / "plugin.json").write_text(json.dumps(
        {"name": name, "version": "0.1.0", "entry": "Plugin.py",
         "capabilities": [name], "enabled": enabled}, ensure_ascii=False), encoding="utf-8")
    default = ("class Plugin:\n"
               "    def handle(self, action, payload):\n"
               "        return {'ok': True, 'action': action}\n")
    (folder / "Plugin.py").write_text(body or default, encoding="utf-8")


class PluginServiceAppTests(unittest.TestCase):
    """分发只认清单，异常必须归一成 failed。"""

    def test_catalog_lists_plugins(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plugin(tmp, "memory")
            catalog = PluginServiceApp(tmp).catalog()
            self.assertTrue(catalog["ok"])
            self.assertEqual([row["name"] for row in catalog["plugins"]], ["memory"])

    def test_handle_dispatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plugin(tmp, "memory")
            app = PluginServiceApp(tmp)
            self.assertEqual(app.handle("memory", "read", {})["action"], "read")

    def test_disabled_plugin_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plugin(tmp, "memory", enabled=False)
            self.assertFalse(PluginServiceApp(tmp).handle("memory", "read")["ok"])

    def test_unknown_plugin_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(PluginServiceApp(tmp).handle("nope", "read")["ok"])

    def test_exception_normalized(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plugin(tmp, "memory",
                    body="class Plugin:\n    def handle(self, action, payload):\n        raise RuntimeError('boom')\n")
            receipt = PluginServiceApp(tmp).handle("memory", "read")
            self.assertFalse(receipt["ok"])
            self.assertIn("boom", receipt["error"])

    def test_not_implemented_is_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plugin(tmp, "memory",
                    body="class Plugin:\n    def handle(self, action, payload):\n        raise NotImplementedError('未迁移')\n")
            self.assertIn("未迁移", PluginServiceApp(tmp).handle("memory", "read")["error"])


if __name__ == "__main__":
    unittest.main()
