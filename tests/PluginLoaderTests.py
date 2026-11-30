"""功能：插件清单加载器的契约测试——发现、校验与启用过滤。

注册参数：无；使用临时目录，不加载真实插件代码。
"""

import json
import tempfile
import unittest
from pathlib import Path

from pluginService.service.PluginLoader import PluginLoader


def _plugin(root, name, create=True, **overrides):
    """root 为插件根；name 为插件名；create 控制是否创建入口文件，其余为清单覆盖。"""
    folder = Path(root) / "plugins" / name
    folder.mkdir(parents=True)
    entry = overrides.get("entry", "Plugin.py")
    if create:
        (folder / entry).write_text("class Plugin:\n    pass\n", encoding="utf-8")
    manifest = {"name": name, "version": overrides.get("version", "1.0.0"),
                "entry": entry, "capabilities": overrides.get("capabilities", ["demo"]),
                "enabled": overrides.get("enabled", True),
                "description": overrides.get("description", "测试插件")}
    (folder / "plugin.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


class PluginLoaderTests(unittest.TestCase):
    """发现只认目录清单，不执行代码。"""

    def test_manifests_and_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plugin(tmp, "memory")
            _plugin(tmp, "news", enabled=False)
            loader = PluginLoader(tmp)
            names = [row.name for row in loader.manifests()]
            self.assertEqual(names, ["memory", "news"])
            self.assertEqual([row.name for row in loader.enabled()], ["memory"])
            self.assertEqual(loader.get("memory").capabilities, ["demo"])

    def test_missing_version_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plugin(tmp, "broken", version="")
            with self.assertRaises(ValueError):
                PluginLoader(tmp).manifests()

    def test_missing_entry_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plugin(tmp, "broken", create=False, entry="Missing.py")
            with self.assertRaises(ValueError):
                PluginLoader(tmp).manifests()

    def test_name_must_match_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            _plugin(tmp, "memory")
            path = Path(tmp) / "plugins" / "memory" / "plugin.json"
            manifest = json.loads(path.read_text(encoding="utf-8"))
            manifest["name"] = "other"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaises(ValueError):
                PluginLoader(tmp).manifests()

    def test_unknown_plugin_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(KeyError):
                PluginLoader(tmp).get("nope")


if __name__ == "__main__":
    unittest.main()
