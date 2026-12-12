"""功能：插件服务的应用层——目录、装配与动作分发。

实现：清单发现交给 PluginLoader，模块加载交给 PluginModule；
     对未启用、未登记、抛错的插件统一返回 failed 回执，不向上抛异常。
注册参数：root 为插件服务根（其下 plugins/）；loader/module_loader 可注入便于测试。
"""

import json
from pathlib import Path
from threading import RLock

from pluginService.service.PluginLoader import PluginLoader
from pluginService.service.PluginModule import PluginModule


class PluginServiceApp:
    """插件动作的唯一入口；HTTP层只负责传输与JSON。"""

    LEGACY_NAMES = {"crawl": "crawler", "windows": "windows"}

    def __init__(self, root, loader=None, settings=None, data_roots=None, data_configs=None):
        """root 为插件源码根；loader/settings 可注入；data_roots/data_configs 绑定业务数据。"""
        self.root = Path(root).resolve()
        self.loader = loader or PluginLoader(self.root)
        self._loaded = {}
        self._load_lock = RLock()
        self.data_roots = {name: Path(path).resolve() for name, path in (data_roots or {}).items()}
        self.data_configs = data_configs or {}
        path = self.root.parent / "config/plugins.json"
        if settings is None:
            settings = json.loads(path.read_text("utf-8-sig")) if path.is_file() else {}
        if "host" in settings or "port" in settings:
            raise ValueError("请将插件监听host/port迁到ServiceCatalog的plugins配置")
        self.overrides = {}
        for row in settings.get("plugins", []):
            name = self.LEGACY_NAMES.get(row["name"], row["name"])
            self.loader.get(name)
            self.overrides[name] = row.get("config") or {}

    def catalog(self):
        """无参数；返回 {ok, plugins:[清单]}，不加载插件代码。"""
        return {"ok": True, "plugins": [row.as_dict() for row in self.loader.manifests()]}

    def handle(self, name, action, payload=None):
        """name 为插件名；action 为动作；payload 为参数；返回统一回执。"""
        try:
            result = self.invoke(name, action, payload or {})
        except NotImplementedError as error:
            return {"ok": False, "error": str(error)}
        except Exception as error:  # noqa: BLE001
            return {"ok": False, "error": "%s 执行失败：%s" % (name, error)}
        if isinstance(result, dict):
            return result
        return {"ok": True, "result": result}

    def invoke(self, name, action, payload):
        """name/action 为已注册调用目标；payload 为参数；异常交统一 MCP 层处理。"""
        return self.plugin(name).handle(action, payload)

    def plugin(self, name):
        """name 为插件名；返回已启用的共享实例。"""
        manifest = self.loader.get(name)
        if not manifest.enabled:
            raise ValueError("插件已禁用：" + name)
        return self._plugin(manifest)

    def close(self):
        """无参数；仅关闭已经加载的插件实例，不为关闭动作重新装配插件。"""
        with self._load_lock:
            loaded = list(self._loaded.values())
        errors = []
        for plugin in loaded:
            close = getattr(plugin, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as error:
                    errors.append(type(error).__name__)
        if errors:
            raise RuntimeError("插件关闭失败：" + ",".join(errors))

    def _plugin(self, manifest):
        """manifest 为清单；返回已实例化插件（按名称缓存）。"""
        with self._load_lock:
            if manifest.name not in self._loaded:
                directory = self.loader.plugins_dir / manifest.name
                config = {**self.overrides.get(manifest.name, {}),
                          **self.data_configs.get(manifest.name, {})}
                self._loaded[manifest.name] = PluginModule(
                    manifest, directory, self.data_roots.get(manifest.name, self.root.parent),
                    config).load()
            return self._loaded[manifest.name]
