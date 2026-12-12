"""功能：编码插件应用入口，统一 MCP 动作交给共享执行器。
注册参数：root 为项目根；executor 可注入假执行器，config 可注入受管任务服务。
"""
import json
from pluginService.plugins.coding.CodexExecutor import CodexExecutor


class Plugin:
    """仅声明本插件能力并转发固定引擎动作。"""

    def __init__(self, root, executor=None, config=None):
        """root 为配置根；executor 默认共享 CLI 执行器，config 绑定受管任务服务。"""
        self.executor = executor or CodexExecutor(root)
        self.task_service = (config or {}).get("taskService")

    def capabilities(self):
        """无参数；返回所属编码能力。"""
        return ["coding"]

    def health(self):
        """无参数。由所属执行器检查固定版本命令。"""
        return self.executor.version_ready()

    def handle(self, action, payload):
        """action 为已注册引擎名；payload 为经 MCP 校验的操作参数。"""
        if action == "dispatch":
            if self.task_service is None:
                raise RuntimeError("编码任务服务未装配")
            value = self.task_service.run(payload)
            return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}],
                    "structuredContent": value, "isError": False}
        return self.executor.execute(action, payload)

    def close(self):
        """无参数；服务退出时回收本插件仍在运行的交互任务。"""
        if hasattr(self.executor, "close"):
            self.executor.close()
