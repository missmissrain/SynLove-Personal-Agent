"""功能：Windows 桌面插件唯一业务入口，查询和调用设备侧 MCP 工具。
实现：公共插件 MCP 层分发动作，统一通讯客户端承担对外 HTTP 与会话协议。
注册参数：root 默认项目根；config 覆盖 config/windowsMcpConfig.json；
url 未显式提供时读取 ServiceCatalog.windows，token 默认空，toolCallTimeoutMs 默认120000毫秒。
"""

import json
from pathlib import Path
from urllib.parse import urlsplit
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
            # 临时项目和隔离测试使用项目自身登记的 serviceConfig，避免强制寻找生产根。
            local_catalog = self.root / "config" / "serviceConfig.json"
            if local_catalog.is_file():
                catalog = json.loads(local_catalog.read_text("utf-8-sig"))
                base_url = catalog.get("services", {}).get("windows", {}).get("baseURL")
                if not base_url:
                    raise ValueError("Windows 服务未登记 baseURL")
            else:
                base_url = ServiceCatalog(root=self.root).get_service("windows")["baseURL"]
            self.url = str(base_url).rstrip("/") + "/mcp"
        self.token = str(data.get("token") or "")
        endpoint = urlsplit(self.url)
        if (endpoint.scheme not in ("http", "https") or not endpoint.hostname
                or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment):
            raise ValueError("Windows MCP 地址无效")
        if endpoint.scheme == "http" and endpoint.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("远程 Windows MCP 必须使用 HTTPS")
        if data.get("enabled") is True and len(self.token) < 32:
            raise ValueError("Windows MCP 缺少独立访问凭据")
        timeout = data.get("toolCallTimeoutMs", 120000)
        if type(timeout) not in (int, float) or not 1000 <= timeout <= 360000:
            raise ValueError("Windows MCP 超时无效")
        self.timeout = float(timeout) / 1000.0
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
        tool = str(payload.get("tool") or "")
        arguments = payload.get("arguments") or {}
        result = self.client.call_tool(tool, arguments)
        if tool == "App" and arguments.get("mode") == "switch" and not result.get("isError"):
            # Windows MCP 的 App 切换在窗口不存在时返回普通文本。
            content = result.get("content", [])
            if len(content) == 1 and content[0].get("type") == "text":
                message = content[0].get("text", "")
                if message.startswith("Application ") and message.endswith(" not found."):
                    return {**result, "isError": True}
        return result
