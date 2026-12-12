"""功能：统一解释插件服务的数据根与业务文件位置。
实现：只读取 plugins.pluginData，拒绝回退到退役的独立业务服务配置。
注册参数：root 为主项目根，registry 为服务目录；默认数据根为主项目根。
"""

from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog


class PluginDataConfig:
    """为插件宿主、计划调度和旧任务迁移提供同一份路径绑定。"""

    DEFAULTS = {
        "reminders": {"databasePath": "runtime/reminders.db",
                      "businessConfigPath": "reminders/config/reminderConfig.json"},
        "news": {"databasePath": "runtime/newsDigest.db",
                 "businessConfigPath": "newsDigest/config/newsDigest.json",
                 "dataDir": "runtime/microServices/digest"},
        "video": {"businessConfigPath": "videoDigest/config/videoDigest.json",
                  "workDir": "runtime/videoService"},
    }

    def __init__(self, root, registry=None):
        """root 为主项目根；registry 可注入隔离目录，构造时校验各插件路径。"""
        self.root = Path(root).resolve()
        try:
            catalog = registry or ServiceCatalog(root=self.root)
        except FileNotFoundError:
            if registry is not None:
                raise
            catalog = None
        plugin = catalog.get_service("plugins") if catalog is not None else {}
        data = plugin.get("pluginData") or {}
        if not isinstance(data, dict):
            raise ValueError("plugins.pluginData 必须为对象")
        if plugin.get("management") == "managed" and any(
                name not in data for name in self.DEFAULTS):
            raise ValueError("托管插件服务必须显式登记 reminders/news/video 数据位置")
        legacy = set(catalog.data.get("services", {})) & {"reminders", "digest", "video"} \
            if catalog is not None else set()
        if legacy:
            raise ValueError("旧业务服务配置尚未迁入 plugins.pluginData：" + ", ".join(sorted(legacy)))
        if any(key in plugin for key in
               ("videoDataRoot", "videoConfigPath", "videoWorkDir")):
            raise ValueError("旧视频数据配置尚未迁入 plugins.pluginData")
        self.roots = {}
        self.configs = {}
        for name, defaults in self.DEFAULTS.items():
            entry = data.get(name) or {}
            if not isinstance(entry, dict):
                raise ValueError("plugins.pluginData.%s 必须为对象" % name)
            path = Path(entry.get("root") or ".")
            self.roots[name] = (self.root / path).resolve()
            self.configs[name] = {**defaults, **{key: value for key, value in entry.items()
                                                 if key != "root"}}

    def root_for(self, name):
        """name 为插件名；返回该插件唯一业务数据根。"""
        return self.roots[name]

    def config_for(self, name):
        """name 为插件名；返回已登记的业务文件相对路径配置。"""
        return self.configs[name].copy()

    def schedule_for(self, name):
        """name 为 news；返回新闻插件自身使用的计划库绝对路径。"""
        cfg = self.configs[name]
        return self.roots[name] / cfg["dataDir"] / "schedule.sqlite"
