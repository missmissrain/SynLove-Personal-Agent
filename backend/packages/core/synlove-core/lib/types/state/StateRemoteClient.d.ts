type Json = Record<string, unknown>;
import type { DeliveryRecord, OutboxRecord } from '../../../../../webhook/webhook-weixin/lib/types/types/domain.ts';
/** 微信状态远程客户端。 */
export declare class StateRemoteClient {
    private readonly rpc;
    /** 读取配置并创建远程状态客户端。 */
    constructor(options?: {
        base_url?: string;
        api_key?: string;
        timeout_ms?: number;
    });
    /** 关闭远程客户端；HTTP 无持久连接，方法保持与本地状态库对称。 */
    close(): void;
    /** 读取游标。 */
    get_cursor(): Promise<string>;
    /** 写入游标。 */
    set_cursor(cursor: string): Promise<void>;
    /** 读取用户会话路由。 */
    get_session_id(user_id: string): Promise<string | undefined>;
    /** 写入用户会话路由。 */
    set_session_id(user_id: string, session_id: string): Promise<void>;
    /** 读取元数据。 */
    get_meta(key: string): Promise<string | undefined>;
    /** 写入元数据。 */
    set_meta(key: string, value: string): Promise<void>;
    /** 按前缀读取元数据。 */
    list_meta_prefix(prefix: string): Promise<Array<{
        key: string;
        value: string;
    }>>;
    /** 删除元数据。 */
    delete_meta(key: string): Promise<void>;
    /** 生成用户当前会话 ID。 */
    session_id_for(user_id: string): Promise<string>;
    /** 读取上下文代次。 */
    context_epoch(user_id: string): Promise<number>;
    /** 递增上下文代次。 */
    bump_context_epoch(user_id: string): Promise<number>;
    /** 清除用户路由。 */
    clear_session_id(user_id: string): Promise<void>;
    /** 列出已有路由的用户。 */
    list_users(): Promise<string[]>;
    /** 清空未完成出站队列。 */
    clear_queue(): Promise<number>;
    /** 读取状态服务诊断快照。 */
    snapshot(): Promise<Json>;
    /** 幂等登记入站投递。 */
    put_delivery_if_absent(record: Json): Promise<boolean>;
    /** 读取入站投递。 */
    get_delivery(delivery_id: string): Promise<Json | undefined>;
    /** 读取入站投递的上下文令牌。 */
    delivery_context_token(delivery_id: string): Promise<string | undefined>;
    /** 更新入站投递状态。 */
    update_delivery(delivery_id: string, status: string, patch?: Json): Promise<boolean>;
    /** 列出未完成入站投递。 */
    list_unfinished_deliveries(limit?: number): Promise<Json[]>;
    /** 检查一批投递是否可提交游标。 */
    batch_committable(delivery_ids: readonly string[]): Promise<boolean>;
    /** 读取最近入站用户。 */
    latest_user_id(): Promise<string | undefined>;
    /** 写入出站队列。 */
    enqueue_outbox(input: Json): Promise<OutboxRecord>;
    /** 读取指定会话下一条出站消息。 */
    next_outbox(session_id: string, now?: number): Promise<OutboxRecord | undefined>;
    /** 读取各会话下一条待发送消息。 */
    next_outbox_per_session(now?: number): Promise<OutboxRecord[]>;
    /** 列出需要恢复的出站消息。 */
    list_pending_outbox(limit?: number): Promise<OutboxRecord[]>;
    /** 读取出站消息。 */
    get_outbox(outbound_id: string): Promise<Json | undefined>;
    /** 标记出站消息发送中。 */
    mark_outbox_sending(outbound_id: string): Promise<void>;
    /** 标记出站消息已发送。 */
    mark_outbox_sent(outbound_id: string): Promise<void>;
    /** 标记出站消息失败。 */
    mark_outbox_failed(outbound_id: string, status: string, error: string, next_retry_at?: number): Promise<void>;
    /** 记录出站消息分段。 */
    mark_outbox_part_sent(outbound_id: string, index: number): Promise<void>;
    /** 读取停放通知。 */
    parked_results(limit?: number): Promise<Json[]>;
    /** 清理过期停放通知。 */
    prune_parked_results(max_age_ms: number, now?: number): Promise<number>;
    /** 限制待发通知数量。 */
    trim_pending_notices(session_id: string, keep?: number): Promise<number>;
    /** 记录轮次上下文。 */
    bind_turn_context(input: Json): Promise<void>;
    /** 读取轮次上下文。 */
    get_turn_context(session_id: string, turn: number): Promise<{
        delivery_id: string;
        user_id: string;
        context_token?: string;
    } | undefined>;
    /** 读取会话最近一条已处理入站消息。 */
    latest_delivery_for_session(session_id: string): Promise<DeliveryRecord | undefined>;
    /** 清理旧轮次上下文。 */
    prune_turn_context(session_id: string, keep?: number): Promise<void>;
    /** 读取当前消费者租约。 */
    get_lease(): Promise<Json | undefined>;
    /** 原子获取消费者租约。 */
    try_acquire_lease(input: Json): Promise<boolean>;
    /** 续租。 */
    heartbeat_lease(owner_id: string): Promise<boolean>;
    /** 释放租约。 */
    release_lease(owner_id: string): Promise<void>;
}
export {};
