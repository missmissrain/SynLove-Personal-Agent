"""Facts 中 QQ 队列与租约的固定 RPC 操作。"""
from facts.qq.QqRepository import QqRepository
from facts.FactToolRpc import FactToolRpc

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
    {"name": "qq_get", "description": "读取一条 QQ 出站记录和投递状态。",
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
handle = FactToolRpc(TOOLS, "qq_", QqRepository).handle
