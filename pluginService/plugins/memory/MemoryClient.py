"""功能：调用记忆服务的统一 MCP 接口。实现：经业务 HTTP 传输并检查协议错误。
注册参数：config 为可选服务配置，缺省使用统一登记的 memory 配置。
"""

from kernel.transport.ServiceTransport import ServiceTransport
from kernel.registry.ServiceCatalog import ServiceCatalog


class MemoryClient:
    """供跨服务调用方使用的记忆接口，不接触存储。"""

    def __init__(self, config=None, root=None):
        """config 为服务端点与鉴权配置，root 为所属项目根；缺省按 root 读取记忆服务登记项。"""
        registry = ServiceCatalog(root=root) if root is not None else ServiceCatalog()
        self.transport = ServiceTransport(config if config is not None else registry.get_service("memory"))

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
