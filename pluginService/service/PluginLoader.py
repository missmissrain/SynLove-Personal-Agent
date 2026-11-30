"""功能：插件清单加载器——按 plugins/<name>/plugin.json 发现插件，供插件服务装配。

实现：只读扫描插件目录，校验必填字段与入口文件存在性；不 import 插件代码，
     真正实例化由插件服务按需完成。一个插件一个目录，目录名即插件名。
注册参数：root 为插件服务根；默认清单文件名 plugin.json，入口字段 entry（默认 Plugin.py）。
"""

import json
from pathlib import Path
from pluginService.service.PluginManifest import PluginManifest


class PluginLoader:
    """插件目录的唯一发现者；不执行插件代码。"""

    def __init__(self, root, manifest_name="plugin.json", default_entry="Plugin.py"):
        """root 为插件服务根（其下有 plugins/）；manifest_name/default_entry 可覆盖。"""
        self.root = Path(root).resolve()
        self.plugins_dir = self.root / "plugins"
        self.manifest_name = manifest_name
        self.default_entry = default_entry

    def directories(self):
        """无参数；返回含清单文件的插件目录列表（按名称排序）。"""
        if not self.plugins_dir.is_dir():
            return []
        return sorted(path for path in self.plugins_dir.iterdir()
                      if path.is_dir() and (path / self.manifest_name).is_file())

    def manifests(self):
        """无参数；返回全部插件清单，字段缺失或入口不存在时抛 ValueError。"""
        return [self._read(path) for path in self.directories()]

    def get(self, name):
        """name 为插件名；返回清单，未找到抛 KeyError。"""
        for manifest in self.manifests():
            if manifest.name == name:
                return manifest
        raise KeyError("未登记的插件：" + str(name))

    def enabled(self):
        """无参数；返回已启用插件清单。"""
        return [manifest for manifest in self.manifests() if manifest.enabled]

    def _read(self, directory):
        """directory 为插件目录；解析并校验清单。"""
        raw = json.loads((directory / self.manifest_name).read_text(encoding="utf-8-sig"))
        name = str(raw.get("name") or directory.name)
        entry = str(raw.get("entry") or self.default_entry)
        if name != directory.name:
            raise ValueError("插件目录名与清单不一致：%s != %s" % (directory.name, name))
        path = (directory / entry).resolve()
        if directory.resolve().parent != self.plugins_dir.resolve() or not path.is_relative_to(directory.resolve()):
            raise ValueError("插件入口必须位于自己的目录：" + name)
        if not path.is_file():
            raise ValueError("插件入口不存在：%s/%s" % (directory.name, entry))
        version = raw.get("version")
        if not isinstance(version, str) or not version.strip():
            raise ValueError("插件缺少 version：" + name)
        capabilities = raw.get("capabilities") or []
        if not isinstance(capabilities, list):
            raise ValueError("capabilities 必须是数组：" + name)
        return PluginManifest(name, version, entry, capabilities,
                              raw.get("enabled", True), raw.get("description", ""),
                              raw.get("tools", []), raw.get("skills", []))
