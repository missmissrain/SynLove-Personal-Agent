"""功能：统一发现和读取插件技能说明，不执行其中的命令。
实现：只接受已启用插件清单声明的文件，以 MCP 文本资源提供。
注册参数：loader 为插件加载器；单份说明最大 256KiB。
"""
from pathlib import Path


class PluginSkills:
    """技能元数据与源码归对应插件，本层统一提供只读接口。"""

    def __init__(self, loader):
        """loader 为服务唯一插件加载器。"""
        self.loader = loader

    def entries(self, allowed_plugin=None):
        """allowed_plugin 为兼容入口的插件范围；返回范围内已启用技能。"""
        entries = {}
        for plugin in self.loader.enabled():
            if allowed_plugin is not None and plugin.name != allowed_plugin:
                continue
            folder = (self.loader.plugins_dir / plugin.name).resolve()
            for item in plugin.skills:
                key = item["name"]
                if not isinstance(key, str) or not key or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in key):
                    raise ValueError("技能名无效")
                path = (folder / item["path"]).resolve()
                if not path.is_relative_to(folder) or not path.is_file():
                    raise ValueError("技能路径越界或缺失：" + plugin.name)
                uri = "skill://%s/%s" % (plugin.name, key)
                if uri in entries:
                    raise ValueError("重复技能：" + uri)
                entries[uri] = ({"uri": uri, "name": plugin.name + "/" + key,
                                 "description": item.get("description", ""), "mimeType": "text/markdown"}, path)
        return entries

    def catalog(self, allowed_plugin=None):
        """allowed_plugin 为可选插件范围；返回资源列表，隐藏服务器路径。"""
        return [item[0] for item in self.entries(allowed_plugin).values()]

    def read(self, uri, allowed_plugin=None):
        """uri 为已登记技能；allowed_plugin 限定范围；返回限长 UTF-8 文本。"""
        meta, path = self.entries(allowed_plugin)[uri]
        with Path(path).open("rb") as stream:
            raw = stream.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            raise ValueError("技能说明超过256KiB")
        return {"contents": [{**meta, "text": raw.decode("utf-8-sig")}]}
