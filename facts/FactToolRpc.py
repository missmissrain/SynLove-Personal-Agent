"""事实工具的公共 MCP 分发。tools 声明允许的工具，prefix 用于取得仓储方法名。"""


class FactToolRpc:
    """只分发已声明的状态操作，并保留原协议回执。"""

    def __init__(self, tools, prefix, repository):
        """tools 为工具清单；prefix 为工具前缀；repository 为仓储构造器。"""
        self.tools, self.repository = tools, repository
        self.actions = {tool["name"]: tool["name"][len(prefix):] for tool in tools}

    def handle(self, message, repository=None):
        """message 为 MCP 请求；repository 可用于替换默认仓储。"""
        result = {}
        if message.get("method") == "tools/list":
            result = {"tools": self.tools}
        elif message.get("method") == "tools/call":
            try:
                params = message.get("params") or {}
                action = self.actions.get(params.get("name"))
                if action is None:
                    raise ValueError("未知事实工具")
                method = getattr(repository or self.repository(), action)
                result = {"structuredContent": method(params.get("arguments") or {})}
            except Exception as error:
                result = {"isError": True, "content": [{"type": "text", "text": str(error)}]}
        return {"jsonrpc": "2.0", "id": message.get("id"), "result": result}
