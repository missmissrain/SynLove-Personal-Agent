"""功能：调用公共插件服务中的记忆 MCP 接口。
实现：只调用 ServiceCatalog.plugins 的 /mcp，协议错误均明确上报。
注册参数：root 为服务目录所属项目根。
"""

from kernel.transport.McpHttpClient import McpHttpClient
from kernel.transport.HttpJson import JsonHttpClient
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.security.ServiceCredential import ServiceCredential


class MemoryClient:
    """供跨服务调用方使用的记忆接口，不接触存储。"""

    def __init__(self, root=None):
        """root 为项目根；只使用公共插件服务登记。"""
        registry = ServiceCatalog(root=root) if root is not None else ServiceCatalog()
        cfg = registry.get_service("plugins")
        token = ServiceCredential.resolve_key(cfg)
        self.mcp = McpHttpClient(cfg["baseURL"].rstrip("/") + "/mcp",
                                 token=token,
                                 timeout=cfg["timeoutSeconds"])
        self.admin_http = JsonHttpClient(cfg["baseURL"], token=token, timeout=cfg["timeoutSeconds"])

    def admin(self, request_id, action, target=None, params=None):
        """request_id 为稳定操作号；action 为管理动作；target/params 为显式操作参数。"""
        body = {"requestId": request_id, "action": action}
        if target is not None:
            body["target"] = target
        if params is not None:
            if not isinstance(params, dict) or set(params) & set(body):
                raise ValueError("记忆管理附加参数无效")
            body.update(params)
        reply = self.admin_http.request_json("POST", "/v1/memory/admin", body)
        if not isinstance(reply, dict) or reply.get("ok") is not True:
            raise RuntimeError("记忆管理服务回执无效")
        return reply["value"]

    def call(self, name, args):
        """name 为记忆工具名，args 为工具参数；成功返回结构化结果。"""
        result = self.mcp.call_tool(name, args)
        if result.get("isError"):
            raise RuntimeError(next((item["text"] for item in result.get("content", []) if "text" in item),
                                    "记忆服务调用失败"))
        return result["structuredContent"]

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
