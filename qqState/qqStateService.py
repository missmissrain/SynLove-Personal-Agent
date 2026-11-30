"""QQ 状态微服务：独立维护 QQ outbox 与网关租约，通过统一 MCP/HTTP RPC 提供读写。

参数：SYNLOVE_QQ_STATE_DB 指向本服务唯一 SQLite 文件；服务不连接 QQ、不发送消息，
只负责幂等队列、分段发送进度和单消费者租约，支持本地或远程部署。
"""

from facts.qq.QqRepository import QqRepository

TOOLS = [
    {"name": "qq_enqueue", "description": "幂等加入 QQ 出站队列。",
     "inputSchema": {"type": "object", "required": ["reply"], "properties": {"reply": {"type": "object"}}}},
    {"name": "qq_list_pending", "description": "读取待发送 QQ 消息。",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}}},
    {"name": "qq_mark_part_sent", "description": "记录 QQ 消息已发送分段。",
     "inputSchema": {"type": "object", "required": ["id", "index"], "properties": {"id": {"type": "string"}, "index": {"type": "integer"}}}},
    {"name": "qq_mark_sent", "description": "标记 QQ 消息已发送并删除队列记录。",
     "inputSchema": {"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}}}},
    {"name": "qq_mark_failed", "description": "记录 QQ 消息失败、重试时间和终态。",
     "inputSchema": {"type": "object", "required": ["id", "error", "nextAt", "terminal"],
                     "properties": {"id": {"type": "string"}, "error": {"type": "string"},
                                    "nextAt": {"type": "integer"}, "terminal": {"type": "boolean"}}}},
    {"name": "qq_get", "description": "读取一条 QQ 出站记录。",
     "inputSchema": {"type": "object", "required": ["id"], "properties": {"id": {"type": "string"}}}},
    {"name": "qq_acquire_lease", "description": "原子获取 QQ 网关唯一消费者租约。",
     "inputSchema": {"type": "object", "required": ["ownerId", "pid", "startedAt", "staleMs", "accountId"],
                     "properties": {"ownerId": {"type": "string"}, "pid": {"type": "integer"},
                                    "startedAt": {"type": "integer"}, "staleMs": {"type": "integer"},
                                    "accountId": {"type": "string"}}}},
    {"name": "qq_get_lease", "description": "读取 QQ 网关租约。",
     "inputSchema": {"type": "object"}},
    {"name": "qq_heartbeat_lease", "description": "续租 QQ 网关租约。",
     "inputSchema": {"type": "object", "required": ["ownerId"], "properties": {"ownerId": {"type": "string"}}}},
    {"name": "qq_release_lease", "description": "释放 QQ 网关租约。",
     "inputSchema": {"type": "object", "required": ["ownerId"], "properties": {"ownerId": {"type": "string"}}}},
    {"name": "qq_snapshot", "description": "读取 QQ 状态快照。",
     "inputSchema": {"type": "object"}},
]
TOOL_ACTIONS = {tool["name"]: tool["name"][3:] for tool in TOOLS}


def handle(message, repository=None):
    """message 为 MCP JSON-RPC；repository 为可选仓储；返回原有协议响应。"""
    method = message.get("method")
    key = message.get("id")
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": key, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = message.get("params") or {}
        try:
            name = params.get("name")
            action = TOOL_ACTIONS.get(name)
            if action is None:
                raise ValueError("未知 QQ 状态工具")
            result = getattr(repository or QqRepository(), action)(params.get("arguments") or {})
            return {"jsonrpc": "2.0", "id": key, "result": {"structuredContent": result}}
        except Exception as error:
            return {"jsonrpc": "2.0", "id": key, "result": {"isError": True, "content": [{"type": "text", "text": str(error)}]}}
    return {"jsonrpc": "2.0", "id": key, "result": {}}
