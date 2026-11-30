"""功能：尚未迁移插件的旧 HTTP 兼容登记表；新工具统一通过 PluginMcp 注册。

注册参数 root 为主项目 Path、config 为可选配置；默认读 config/plugins.json。
每项登记 name、module、class、description；启动时实例化一次，全部失败都明确报错。
所有插件迁移完成后删除本兼容类，不再向此登记表添加插件。
"""
import importlib
import json
from pathlib import Path


class PluginRegistry:
    """按配置加载插件实例，提供目录与查找。"""

    def __init__(self, root, config=None, app=None):
        """root 为项目根；config 可覆盖登记；app 复用已迁插件的实例。"""
        self.root = Path(root)
        path = self.root / "config" / "plugins.json"
        data = dict(config or {})
        if not data:
            data = json.loads(path.read_text("utf-8-sig")) if path.is_file() else {}
        self.host = str(data.get("host") or "127.0.0.1")
        self.port = int(data.get("port") or 8830)
        self.plugins = {}
        for item in data.get("plugins") or []:
            name = str(item.get("name") or "").strip()
            module_name = str(item.get("module") or "").strip()
            class_name = str(item.get("class") or "").strip()
            if not name or not module_name or not class_name:
                raise ValueError("插件登记缺少 name/module/class")
            if (module_name, class_name) == ("plugins.music.MusicPlugin", "MusicPlugin"):
                if app is None:
                    from pluginService.service.PluginServiceApp import PluginServiceApp
                    app = PluginServiceApp(self.root / "pluginService")
                plugin = app.plugin("music")
                plugin.service.overrides.update(item.get("config") or {})
                self.plugins[name] = plugin
                continue
            if (module_name, class_name) == ("plugins.crawl.CrawlPlugin", "CrawlPlugin"):
                module_name, class_name = "pluginService.plugins.crawler.Plugin", "Plugin"
            if (module_name, class_name) == ("plugins.windows.WindowsPlugin", "WindowsPlugin"):
                module_name, class_name = "pluginService.plugins.windows.Plugin", "Plugin"
            module = importlib.import_module(module_name)
            factory = getattr(module, class_name)
            self.plugins[name] = factory(self.root, item.get("config") or {})

    def get(self, name):
        """name 为插件名；返回实例，不存在返回 None。"""
        return self.plugins.get(str(name))

    def catalog(self):
        """无参数；返回所有插件的动作目录。"""
        items = []
        for name, plugin in sorted(self.plugins.items()):
            items.append({"name": name, "description": getattr(plugin, "description", ""),
                          "actions": plugin.actions()})
        return {"updatedAt": __import__("time").time(), "plugins": items}
