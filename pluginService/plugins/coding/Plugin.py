"""功能：编码插件应用入口，统一 MCP 动作交给共享执行器。
注册参数：root 为项目根；executor 可注入假执行器，默认使用 CodexExecutor。
"""
from pluginService.plugins.coding.CodexExecutor import CodexExecutor


class Plugin:
    """仅声明本插件能力并转发固定引擎动作。"""

    def __init__(self, root, executor=None):
        """root 为配置根；executor 默认共享 CLI 执行器。"""
        self.executor = executor or CodexExecutor(root)

    def capabilities(self):
        """无参数；返回所属编码能力。"""
        return ["coding"]

    def health(self):
        """无参数。由所属执行器检查固定版本命令。"""
        return self.executor.version_ready()

    def handle(self, action, payload):
        """action 为已注册引擎名；payload 为经 MCP 校验的操作参数。"""
        return self.executor.execute(action, payload)
