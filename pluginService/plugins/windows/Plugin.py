"""功能：Windows 桌面插件唯一业务入口，查询和调用设备侧 MCP 工具。
实现：公共插件 MCP 层分发动作，统一通讯客户端承担对外 HTTP 与会话协议。
注册参数：root 默认项目根；config 覆盖 config/windowsMcpConfig.json；
url 未显式提供时读取 ServiceCatalog.windows，token 默认空，toolCallTimeoutMs 默认120000毫秒。
"""

import json
from pathlib import Path
from kernel.transport.McpHttpClient import McpHttpClient
from kernel.registry.ServiceCatalog import ServiceCatalog


class Plugin:
    """只拥有桌面工具适配，不创建 GUI 进程或访问其他服务数据库。"""

    name = "windows"
    description = "Windows 桌面 MCP：窗口、输入、系统操作（工具由 windows_mcp 提供）"

    def __init__(self, root=None, config=None):
        """root 为项目根；config 为服务端配置覆盖，不从工具输入读取凭据或地址。"""
        self.root = Path(root).resolve() if root else Path(__file__).resolve().parents[4]
        path = self.root / "config" / "windowsMcpConfig.json"
        data = json.loads(path.read_text("utf-8-sig")) if path.is_file() else {}
        data.update(dict(config or {}))
        if data.get("url"):
            self.url = str(data["url"])
        else:
            catalog_path = self.root / "config" / "serviceConfig.json"
            catalog = ServiceCatalog(str(catalog_path)) if catalog_path.is_file() else ServiceCatalog(root=self.root)
            base_url = catalog.get_service("windows")["baseURL"]
            self.url = str(base_url).rstrip("/") + "/mcp"
        self.token = str(data.get("token") or "")
        self.timeout = float(data.get("toolCallTimeoutMs") or 120000) / 1000.0
        self.client = None

    def capabilities(self):
        """无参数；返回本插件能力名。"""
        return ["windows"]

    def handle(self, action, payload):
        """action 为 tools/call；payload 为工具名和参数；返回设备原始结果。"""
        if action not in ("tools", "call"):
            raise KeyError("未知动作：" + action)
        if self.client is None:
            self.client = McpHttpClient(self.url, token=self.token, timeout=self.timeout)
        if action == "tools":
            return self.client.tools()
        return self.client.call_tool(str(payload.get("tool") or ""),
                                     payload.get("arguments") or {})

    def call(self, action, payload):
        """action/payload 为迁移期 HTTP 参数；复用同一业务入口。"""
        return self.handle(action, payload or {})

    def actions(self):
        """无参数；返回迁移期 HTTP 动作目录，不执行桌面操作。"""
        return [{"name": "tools", "description": "列出桌面 MCP 提供的工具", "args": {}},
                {"name": "call", "description": "调用一个桌面工具",
                 "args": {"tool": "工具名", "arguments": "工具参数对象"}}]
