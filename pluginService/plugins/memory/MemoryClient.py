"""功能：调用记忆服务的统一 MCP 接口。实现：经业务 HTTP 传输并检查协议错误。
注册参数：config 为可选服务配置，缺省使用统一登记的 memory 配置。
"""

from microServices.ServiceTransport import ServiceTransport
from kernel.registry.ServiceCatalog import ServiceCatalog


class MemoryClient:
    """供跨服务调用方使用的记忆接口，不接触存储。"""

    def __init__(self, config=None):
        """config 为服务端点与鉴权配置，缺省读取记忆服务登记项。"""
        self.transport = ServiceTransport(config if config is not None else ServiceCatalog().get_service("memory"))

    def call(self, name, args):
        """name 为记忆工具名，args 为工具参数；成功返回结构化结果。"""
        result = self.call_mcp(name, args)
        if result.get("isError"):
            raise RuntimeError(next((item["text"] for item in result.get("content", []) if "text" in item),
                                    "记忆服务调用失败"))
        return result["structuredContent"]

    def call_mcp(self, name, args):
        """name 为工具名，args 为参数；返回原始 MCP 业务结果及业务错误。"""
        reply = self.transport.call({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                     "params": {"name": name, "arguments": args}})
        if "error" in reply:
            raise RuntimeError(reply["error"]["message"])
        return reply["result"]
