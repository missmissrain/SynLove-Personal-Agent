"""功能：桌面插件（Windows）的插件服务入口——把动作转交既有 WindowsPlugin。

实现：迁移期直接复用 plugins.windows.WindowsPlugin.call，桌面控制逻辑只有一份；
     插件服务负责发现与分发。迁移完成后可内联实现。
注册参数：root 为仓库根（默认按文件位置推断）；无状态、无缓存。
"""

from pathlib import Path


class Plugin:
    """桌面插件的唯一入口；只做参数转发与错误归一。"""

    name = "windows"

    def __init__(self, root=None):
        """root 为仓库根；不传时按本文件位置推断。"""
        self.root = Path(root).resolve() if root else Path(__file__).resolve().parents[3]
        self._impl = None

    def capabilities(self):
        """无参数；返回本插件能力名。"""
        return ["windows"]

    def implementation(self):
        """无参数；懒加载既有 WindowsPlugin 实例。"""
        if self._impl is None:
            from plugins.windows.WindowsPlugin import WindowsPlugin
            self._impl = WindowsPlugin(self.root)
        return self._impl

    def handle(self, action, payload):
        """action 为动作名；payload 为参数；返回动作结果。"""
        return self.implementation().call(action, payload or {})
