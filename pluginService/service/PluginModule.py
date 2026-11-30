"""功能：按插件清单加载入口模块并实例化 Plugin 类。

实现：用 importlib 按文件路径加载，不依赖包结构；只接受清单声明的入口文件，
     加载前校验文件存在，加载失败抛 ValueError 并带插件名。
注册参数：无；由 PluginLoader 调用。
"""

import importlib.util
import inspect
import sys


class PluginModule:
    """插件入口模块的加载器；一个实例只加载一个插件。"""

    def __init__(self, manifest, directory, root=None, config=None):
        """manifest/directory 为插件清单与目录；root/config 为部署参数。"""
        self.manifest = manifest
        self.directory = directory
        self.root = root
        self.config = config

    def load(self):
        """无参数；返回 Plugin 实例，失败抛 ValueError。"""
        path = self.directory / self.manifest.entry
        if not path.resolve().is_relative_to(self.directory.resolve()):
            raise ValueError("插件入口越界：" + self.manifest.name)
        if not path.is_file():
            raise ValueError("插件入口不存在：" + str(path))
        module_name = "plugin_entry_" + self.manifest.name
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise ValueError("插件入口无法加载：" + self.manifest.name)
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception as error:  # noqa: BLE001
            raise ValueError("插件入口执行失败：%s：%s" % (self.manifest.name, error)) from error
        plugin_class = getattr(module, "Plugin", None)
        if plugin_class is None:
            raise ValueError("插件缺少 Plugin 类：" + self.manifest.name)
        params = inspect.signature(plugin_class).parameters
        options = {key: value for key, value in (("root", self.root), ("config", self.config))
                   if value is not None and key in params}
        return plugin_class(**options)
