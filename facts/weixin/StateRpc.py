"""Facts 微信状态 RPC，复用服务装配的账本与固定操作列表。"""
from threading import RLock


lock = RLock()

def handle(message, repository):
    """message 为微信状态 JSON-RPC，repository 为 Facts 所属仓储。"""
    request_id = message.get("id")
    if message.get("method") != "tools/call":
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "unsupported method"}}
    args = (message.get("params") or {}).get("arguments") or {}
    name = (message.get("params") or {}).get("name")
    with lock:
        try:
            with repository.session() as state:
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
