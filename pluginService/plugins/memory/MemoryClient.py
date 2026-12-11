"""功能：调用公共插件服务中的记忆 MCP 接口。
实现：默认调用 ServiceCatalog.plugins 的 /mcp；显式 config 仅供旧服务迁移验证，协议错误均明确上报。
注册参数：config 为可选迁移测试端点，root 为服务目录所属项目根。
"""

from kernel.transport.ServiceTransport import ServiceTransport
from kernel.transport.McpHttpClient import McpHttpClient
from kernel.registry.ServiceCatalog import ServiceCatalog
from services.ServiceCredential import ServiceCredential


class MemoryClient:
    """供跨服务调用方使用的记忆接口，不接触存储。"""

    def __init__(self, config=None, root=None):
        """config 为显式迁移测试端点，root 为项目根；默认只使用公共插件服务。"""
        registry = ServiceCatalog(root=root) if root is not None else ServiceCatalog()
        self.transport = ServiceTransport(config) if config is not None else None
        cfg = registry.get_service("plugins") if config is None else None
        self.mcp = (McpHttpClient(cfg["baseURL"].rstrip("/") + "/mcp",
                                  token=ServiceCredential.resolve_key(cfg),
                                  timeout=cfg["timeoutSeconds"]) if cfg is not None else None)

    def call(self, name, args):
        """name 为记忆工具名，args 为工具参数；成功返回结构化结果。"""
        result = self.call_mcp(name, args)
        if result.get("isError"):
            raise RuntimeError(next((item["text"] for item in result.get("content", []) if "text" in item),
                                    "记忆服务调用失败"))
        return result["structuredContent"]

    def call_mcp(self, name, args):
        """name 为工具名，args 为参数；返回原始 MCP 业务结果及业务错误。"""
        if self.mcp is not None:
            return self.mcp.call_tool(name, args)
        reply = self.transport.call({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                     "params": {"name": name, "arguments": args}})
        if "error" in reply:
            raise RuntimeError(reply["error"]["message"])
        return reply["result"]

    def read_entries(self, since, until=None):
        """since/until 为毫秒闭开窗口；逐页产生全部条目，失败直接传播，不回退本地文件。"""
        offset = 0
        while True:
            args = {"since": since, "offset": offset}
            if until is not None:
                args["until"] = until
            page = self.call("memory_read_window", args)
            yield from page["entries"]
            next_offset = page["nextOffset"]
            if next_offset is None:
                return
            if not isinstance(next_offset, int) or next_offset <= offset:
                raise RuntimeError("记忆服务分页游标未前进")
            offset = next_offset
