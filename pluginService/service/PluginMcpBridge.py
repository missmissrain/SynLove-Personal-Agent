"""功能：为 Harness 提供统一插件服务的 stdio MCP 桥接。

实现：只读取指定插件清单来做工具白名单与旧名称映射，实际初始化、工具发现和调用
全部通过 ServiceCatalog 登记的插件服务 /mcp；桥接层不加载插件实现、不打开插件数据库。
注册参数：第一个参数为插件名，第二个参数为项目根目录；插件地址来自 ServiceCatalog。
"""
import json
import sys
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.McpHttpClient import McpHttpClient


class PluginMcpBridge:
    """统一插件服务的固定插件 stdio 入口。"""

    ALIASES = {"digest_schedule": "news_schedule", "digest_run": "news_run",
               "memory_recent": "self_memory_recent", "memory_search": "self_memory_search"}

    def __init__(self, name, root=None):
        """name 为插件名；root 为项目根目录；只允许已登记插件。"""
        self.name = str(name)
        self.root = Path(root or Path(__file__).resolve().parents[2]).resolve()
        manifest = self.root / "pluginService" / "plugins" / self._plugin_name() / "plugin.json"
        if not manifest.is_file():
            raise ValueError("未登记插件：" + self.name)
        raw = json.loads(manifest.read_text(encoding="utf-8-sig"))
        self.owner = str(raw.get("name") or "")
        self.allowed = {str(item.get("name")) for item in raw.get("tools", [])
                        if isinstance(item, dict) and item.get("name")}
        if self.name == "history":
            self.allowed &= {"self_memory_recent", "self_memory_search"}
        if self.name == "kugou":
            self.allowed = {name for name in self.allowed if name.startswith("kugou_")}
        if not self.owner or not self.allowed:
            raise ValueError("插件清单没有可用工具：" + self.name)
        cfg = ServiceCatalog(root=self.root).get_service("plugins")
        base = str(cfg.get("baseURL") or "").rstrip("/")
        if not base:
            raise ValueError("plugins.baseURL 未登记")
        token = ""
        key_name = cfg.get("apiKeyEnv")
        if key_name:
            import os
            token = os.environ.get(key_name, "")
        self.client = McpHttpClient(base + "/mcp", token=token,
                                    timeout=float(cfg.get("timeoutSeconds", 120)))

    def _plugin_name(self):
        """无参数；返回旧服务名对应的规范插件名。"""
        return {"digest": "news", "history": "memory", "kugou": "music"}.get(self.name, self.name)

    def handle(self, message):
        """message 为 stdio MCP 请求；返回统一 JSON-RPC 回执。"""
        if not isinstance(message, dict):
            raise ValueError("MCP 请求必须是对象")
        key = message.get("id")
        method = message.get("method")
        if "id" not in message:
            return None
        if method in ("initialize", "ping"):
            return {"jsonrpc": "2.0", "id": key,
                    "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                               "serverInfo": {"name": self.owner, "version": "1.0"}}
                    if method == "initialize" else {}}
        if method == "tools/list":
            tools = [item for item in self.client.tools()
                     if isinstance(item, dict) and item.get("name") in self.allowed]
            if self.name in ("digest", "history"):
                aliases = {value: key for key, value in self.ALIASES.items()}
                tools = [{**item, "name": aliases.get(item["name"], item["name"])} for item in tools]
            return {"jsonrpc": "2.0", "id": key, "result": {"tools": tools}}
        if method != "tools/call":
            return {"jsonrpc": "2.0", "id": key,
                    "error": {"code": -32601, "message": "unsupported method"}}
        params = message.get("params") or {}
        name = params.get("name")
        target = self.ALIASES.get(name, name) if self.name in ("digest", "history") else name
        if target not in self.allowed:
            return {"jsonrpc": "2.0", "id": key,
                    "error": {"code": -32602, "message": "工具不属于当前插件"}}
        result = self.client.call_tool(target, params.get("arguments") or {})
        return {"jsonrpc": "2.0", "id": key, "result": result}

    def run_stdio(self):
        """无参数；逐行处理有限大小 JSON，异常返回协议错误并继续等待。"""
        for line in sys.stdin:
            try:
                if len(line.encode("utf-8")) > 1024 * 1024:
                    raise ValueError("MCP 请求过大")
                result = self.handle(json.loads(line))
            except Exception as error:  # noqa: BLE001
                result = {"jsonrpc": "2.0", "id": None,
                          "error": {"code": -32603, "message": str(error)}}
            if result is not None:
                print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    PluginMcpBridge(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None).run_stdio()
