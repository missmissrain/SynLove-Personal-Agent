"""微信状态微服务。参数为 SQLite 数据库路径；通过 JSON-RPC 提供游标、路由、投递、outbox 和租约操作。

该服务只维护一份微信链路状态库，所有写操作在 SQLite 事务内完成；不启动微信轮询、不发送消息，
也不管理模型。正式切换前不得让它与主进程同时写同一数据库。
"""

import json
import sys
from pathlib import Path
from threading import RLock

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from facts.weixin.StateRepository import StateRepository

lock = RLock()

TOOLS = [
    {"name": "state_get_cursor", "description": "读取微信轮询游标。", "inputSchema": {"type": "object"}},
    {"name": "state_set_cursor", "description": "提交微信轮询游标。",
     "inputSchema": {"type": "object", "required": ["cursor"], "properties": {"cursor": {"type": "string"}}}},
    {"name": "state_get_session", "description": "读取用户到会话的路由。",
     "inputSchema": {"type": "object", "required": ["userId"], "properties": {"userId": {"type": "string"}}}},
    {"name": "state_set_session", "description": "设置用户到会话的路由。",
     "inputSchema": {"type": "object", "required": ["userId", "sessionId"],
                     "properties": {"userId": {"type": "string"}, "sessionId": {"type": "string"}}}},
    {"name": "state_get_meta", "description": "读取状态元数据。",
     "inputSchema": {"type": "object", "required": ["key"], "properties": {"key": {"type": "string"}}}},
    {"name": "state_set_meta", "description": "写入状态元数据。",
     "inputSchema": {"type": "object", "required": ["key", "value"], "properties": {"key": {"type": "string"}, "value": {"type": "string"}}}},
    {"name": "state_list_meta_prefix", "description": "按前缀列出状态元数据。",
     "inputSchema": {"type": "object", "required": ["prefix"], "properties": {"prefix": {"type": "string"}}}},
    {"name": "state_delete_meta", "description": "删除状态元数据。",
     "inputSchema": {"type": "object", "required": ["key"], "properties": {"key": {"type": "string"}}}},
    {"name": "state_session_id_for", "description": "按用户和上下文代次生成稳定会话 ID。",
     "inputSchema": {"type": "object", "required": ["userId"], "properties": {"userId": {"type": "string"}}}},
    {"name": "state_context_epoch", "description": "读取用户上下文代次。",
     "inputSchema": {"type": "object", "required": ["userId"], "properties": {"userId": {"type": "string"}}}},
    {"name": "state_bump_context_epoch", "description": "递增用户上下文代次。",
     "inputSchema": {"type": "object", "required": ["userId"], "properties": {"userId": {"type": "string"}}}},
    {"name": "state_clear_session", "description": "清除用户会话路由。",
     "inputSchema": {"type": "object", "required": ["userId"], "properties": {"userId": {"type": "string"}}}},
    {"name": "state_list_users", "description": "列出有会话路由的用户。", "inputSchema": {"type": "object"}},
    {"name": "state_clear_queue", "description": "清理未完成出站队列。", "inputSchema": {"type": "object"}},
    {"name": "state_get_delivery", "description": "读取一条入站投递记录。",
     "inputSchema": {"type": "object", "required": ["deliveryId"],
                     "properties": {"deliveryId": {"type": "string"}}}},
    {"name": "state_delivery_context_token", "description": "读取入站投递的上下文令牌。",
     "inputSchema": {"type": "object", "required": ["deliveryId"], "properties": {"deliveryId": {"type": "string"}}}},
    {"name": "state_put_delivery", "description": "幂等登记一条入站投递。",
     "inputSchema": {"type": "object", "required": ["record"], "properties": {"record": {"type": "object"}}}},
    {"name": "state_update_delivery", "description": "按期望状态原子更新投递状态。",
     "inputSchema": {"type": "object", "required": ["deliveryId", "status"],
                     "properties": {"deliveryId": {"type": "string"}, "status": {"type": "string"},
                                    "patch": {"type": "object"}}}},
    {"name": "state_latest_user", "description": "读取最近入站消息的用户。", "inputSchema": {"type": "object"}},
    {"name": "state_list_unfinished_deliveries", "description": "列出需要恢复的入站投递。",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}}},
    {"name": "state_batch_committable", "description": "判断一批投递是否可以提交游标。",
     "inputSchema": {"type": "object", "required": ["deliveryIds"], "properties": {"deliveryIds": {"type": "array"}}}},
    {"name": "state_enqueue_outbox", "description": "将出站消息原子写入队列。",
     "inputSchema": {"type": "object", "required": ["input"], "properties": {"input": {"type": "object"}}}},
    {"name": "state_next_outbox", "description": "读取指定会话下一条可发送消息。",
     "inputSchema": {"type": "object", "required": ["sessionId"], "properties": {"sessionId": {"type": "string"}, "now": {"type": "integer"}}}},
    {"name": "state_next_outbox_per_session", "description": "读取各会话下一条可发送消息。", "inputSchema": {"type": "object", "properties": {"now": {"type": "integer"}}}},
    {"name": "state_mark_outbox_sending", "description": "标记出站消息为发送中。",
     "inputSchema": {"type": "object", "required": ["outboundId"], "properties": {"outboundId": {"type": "string"}}}},
    {"name": "state_get_outbox", "description": "读取出站消息。", "inputSchema": {"type": "object", "required": ["outboundId"], "properties": {"outboundId": {"type": "string"}}}},
    {"name": "state_list_pending_outbox", "description": "列出需要恢复的出站消息。", "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}}},
    {"name": "state_mark_outbox_part_sent", "description": "记录出站消息已成功发送的分段。",
     "inputSchema": {"type": "object", "required": ["outboundId", "index"], "properties": {"outboundId": {"type": "string"}, "index": {"type": "integer"}}}},
    {"name": "state_mark_outbox_sent", "description": "标记出站消息已发送。", "inputSchema": {"type": "object", "required": ["outboundId"], "properties": {"outboundId": {"type": "string"}}}},
    {"name": "state_mark_outbox_failed", "description": "标记出站消息失败及重试时间。",
     "inputSchema": {"type": "object", "required": ["outboundId", "status", "error"], "properties": {"outboundId": {"type": "string"}, "status": {"type": "string"}, "error": {"type": "string"}, "nextRetryAt": {"type": "integer"}}}},
    {"name": "state_parked_results", "description": "读取停放的通知结果。", "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}}},
    {"name": "state_prune_parked_results", "description": "清理过期停放结果。", "inputSchema": {"type": "object", "required": ["maxAgeMs"], "properties": {"maxAgeMs": {"type": "integer"}, "now": {"type": "integer"}}}},
    {"name": "state_trim_pending_notices", "description": "限制每会话待发通知数量。", "inputSchema": {"type": "object", "required": ["sessionId"], "properties": {"sessionId": {"type": "string"}, "keep": {"type": "integer"}}}},
    {"name": "state_bind_turn_context", "description": "绑定会话轮次上下文。", "inputSchema": {"type": "object", "required": ["input"], "properties": {"input": {"type": "object"}}}},
    {"name": "state_get_turn_context", "description": "读取会话轮次上下文。", "inputSchema": {"type": "object", "required": ["sessionId", "turn"], "properties": {"sessionId": {"type": "string"}, "turn": {"type": "integer"}}}},
    {"name": "state_latest_delivery_for_session", "description": "读取会话最近一条已处理入站消息。", "inputSchema": {"type": "object", "required": ["sessionId"], "properties": {"sessionId": {"type": "string"}}}},
    {"name": "state_prune_turn_context", "description": "清理旧会话轮次上下文。", "inputSchema": {"type": "object", "required": ["sessionId"], "properties": {"sessionId": {"type": "string"}, "keep": {"type": "integer"}}}},
    {"name": "state_get_lease", "description": "读取消费者租约。", "inputSchema": {"type": "object"}},
    {"name": "state_try_acquire_lease", "description": "原子获取唯一消费者租约。", "inputSchema": {"type": "object", "required": ["input"], "properties": {"input": {"type": "object"}}}},
    {"name": "state_heartbeat_lease", "description": "续租消费者租约。", "inputSchema": {"type": "object", "required": ["ownerId"], "properties": {"ownerId": {"type": "string"}}}},
    {"name": "state_release_lease", "description": "释放消费者租约。", "inputSchema": {"type": "object", "required": ["ownerId"], "properties": {"ownerId": {"type": "string"}}}},
    {"name": "state_snapshot", "description": "读取状态库只读快照。", "inputSchema": {"type": "object"}},
]


def handle(message, repository=None):
    """message 为 JSON-RPC；repository 可选注入；仅分发固定白名单操作。"""
    request_id = message.get("id")
    method = message.get("method")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": request_id, "result": {
            "protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
            "serverInfo": {"name": "synlove-state", "version": "1.0.0"}}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
    if method != "tools/call":
        return {"jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32601, "message": f"unsupported method: {method}"}}
    args = (message.get("params") or {}).get("arguments") or {}
    name = (message.get("params") or {}).get("name")
    with lock:
        try:
            with (repository or StateRepository()).session() as state:
                if name == "state_get_cursor":
                    result = {"cursor": state.get_cursor()}
                elif name == "state_set_cursor":
                    result = {"updated": state.set_cursor(args.get("cursor", ""))}
                elif name == "state_get_session":
                    result = {"sessionId": state.get_session(args.get("userId", ""))}
                elif name == "state_set_session":
                    result = {"updated": state.set_session(args["userId"], args["sessionId"])}
                elif name == "state_get_meta":
                    result = {"value": state.get_meta(args["key"])}
                elif name == "state_set_meta":
                    result = {"updated": state.set_meta(args["key"], args["value"])}
                elif name == "state_list_meta_prefix":
                    result = {"items": state.list_meta_prefix(args["prefix"])}
                elif name == "state_delete_meta":
                    result = {"deleted": state.delete_meta(args["key"])}
                elif name == "state_session_id_for":
                    result = {"sessionId": state.session_id_for(args["userId"])}
                elif name == "state_context_epoch":
                    result = {"epoch": state.context_epoch(args["userId"])}
                elif name == "state_bump_context_epoch":
                    result = {"epoch": state.bump_context_epoch(args["userId"])}
                elif name == "state_clear_session":
                    result = {"deleted": state.clear_session(args["userId"])}
                elif name == "state_list_users":
                    result = {"users": state.list_users()}
                elif name == "state_clear_queue":
                    result = {"removed": state.clear_queue()}
                elif name == "state_get_delivery":
                    result = {"delivery": state.get_delivery(args["deliveryId"])}
                elif name == "state_delivery_context_token":
                    result = {"contextToken": state.delivery_context_token(args["deliveryId"])}
                elif name == "state_put_delivery":
                    result = {"first": state.put_delivery(args["record"])}
                elif name == "state_update_delivery":
                    result = {"updated": state.update_delivery(args["deliveryId"], args["status"], args.get("patch"))}
                elif name == "state_latest_user":
                    result = {"userId": state.latest_user()}
                elif name == "state_list_unfinished_deliveries":
                    result = {"deliveries": state.list_unfinished_deliveries(args.get("limit", 200))}
                elif name == "state_batch_committable":
                    result = {"committable": state.batch_committable(args.get("deliveryIds", []))}
                elif name == "state_enqueue_outbox":
                    result = {"outbox": state.enqueue_outbox(args["input"])}
                elif name == "state_next_outbox":
                    result = {"outbox": state.next_outbox(args["sessionId"], args.get("now"))}
                elif name == "state_next_outbox_per_session":
                    result = {"outbox": state.next_outbox_per_session(args.get("now"))}
                elif name == "state_mark_outbox_sending":
                    result = {"updated": state.mark_outbox(args["outboundId"], "sending", args)}
                elif name == "state_mark_outbox_part_sent":
                    result = {"updated": state.mark_outbox(args["outboundId"], "part_sent", args)}
                elif name == "state_mark_outbox_sent":
                    result = {"updated": state.mark_outbox(args["outboundId"], "sent", args)}
                elif name == "state_mark_outbox_failed":
                    result = {"updated": state.mark_outbox(args["outboundId"], "failed", args)}
                elif name == "state_get_outbox":
                    result = {"outbox": state.get_outbox(args["outboundId"])}
                elif name == "state_list_pending_outbox":
                    result = {"outbox": state.list_pending_outbox(args.get("limit", 500))}
                elif name == "state_parked_results":
                    result = {"results": state.parked_results(args.get("limit", 20))}
                elif name == "state_prune_parked_results":
                    result = {"removed": state.prune_parked_results(args["maxAgeMs"], args.get("now"))}
                elif name == "state_trim_pending_notices":
                    result = {"removed": state.trim_pending_notices(args["sessionId"], args.get("keep", 3))}
                elif name == "state_bind_turn_context":
                    result = {"updated": state.bind_turn_context(args["input"])}
                elif name == "state_get_turn_context":
                    result = {"context": state.get_turn_context(args["sessionId"], args["turn"])}
                elif name == "state_latest_delivery_for_session":
                    result = {"delivery": state.latest_delivery_for_session(args["sessionId"])}
                elif name == "state_prune_turn_context":
                    result = {"updated": state.prune_turn_context(args["sessionId"], args.get("keep", 20))}
                elif name == "state_get_lease":
                    result = {"lease": state.get_lease()}
                elif name == "state_try_acquire_lease":
                    result = {"acquired": state.try_acquire_lease(args["input"])}
                elif name == "state_heartbeat_lease":
                    result = {"updated": state.heartbeat_lease(args["ownerId"])}
                elif name == "state_release_lease":
                    result = {"updated": state.release_lease(args["ownerId"])}
                elif name == "state_snapshot":
                    result = state.snapshot()
                else:
                    raise ValueError(f"未知工具：{name}")
                return {"jsonrpc": "2.0", "id": request_id, "result": {"structuredContent": result}}
        except Exception as error:
            return {"jsonrpc": "2.0", "id": request_id,
                    "result": {"isError": True, "content": [{"type": "text", "text": str(error)}]}}


def main():
    """无参数；读取 stdin JSON-RPC 并逐条输出。"""
    for raw in sys.stdin:
        if not raw.strip():
            continue
        try:
            result = handle(json.loads(raw))
            if result is not None:
                print(json.dumps(result, ensure_ascii=False), flush=True)
        except json.JSONDecodeError:
            continue


if __name__ == "__main__":
    main()
