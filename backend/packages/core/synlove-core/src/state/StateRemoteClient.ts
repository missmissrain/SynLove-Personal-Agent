/**
 * 微信状态远程端口。参数为 state 服务地址、鉴权环境变量和请求超时。
 *
 * 本类只负责通过统一 MCP/HTTP RPC 访问 state 微服务，不复制 SQLite、不做本地回退，
 * 也不判断微信平台令牌是否有效。启用远程状态时，调用方必须把整个状态域切换到本类。
 */
import { ServiceRpcClient } from '../../../../../../kernel/transport/ServiceRpcClient.ts'
import { service_config } from '../../../../../../kernel/registry/ServiceCatalog.ts'

type Json = Record<string, unknown>
import type { DeliveryRecord, OutboxRecord } from '../../../../webhook/webhook-weixin/src/types/domain.ts'

/** 微信状态远程客户端。 */
export class StateRemoteClient {
  private readonly rpc: ServiceRpcClient

  /** 读取配置并创建远程状态客户端。 */
  constructor(options: { base_url?: string; api_key?: string; timeout_ms?: number } = {}) {
    const cfg = service_config('facts', options)
    this.rpc = new ServiceRpcClient({ ...cfg, base_url: cfg.base_url.replace(/\/v1$/, '') + '/v1/facts/channels/weixin' }, 'facts')
  }

  /** 关闭远程客户端；HTTP 无持久连接，方法保持与本地状态库对称。 */
  close(): void {}



  /** 读取游标。 */
  async get_cursor(): Promise<string> { return String((await this.rpc.call('state_get_cursor')).cursor ?? '') }
  /** 写入游标。 */
  async set_cursor(cursor: string): Promise<void> { await this.rpc.call('state_set_cursor', { cursor }) }
  /** 读取用户会话路由。 */
  async get_session_id(user_id: string): Promise<string | undefined> {
    const value = (await this.rpc.call('state_get_session', { userId: user_id })).sessionId
    return typeof value === 'string' ? value : undefined
  }
  /** 写入用户会话路由。 */
  async set_session_id(user_id: string, session_id: string): Promise<void> {
    await this.rpc.call('state_set_session', { userId: user_id, sessionId: session_id })
  }
  /** 读取元数据。 */
  async get_meta(key: string): Promise<string | undefined> {
    const value = (await this.rpc.call('state_get_meta', { key })).value
    return typeof value === 'string' ? value : undefined
  }
  /** 写入元数据。 */
  async set_meta(key: string, value: string): Promise<void> {
    await this.rpc.call('state_set_meta', { key, value })
  }
  /** 按前缀读取元数据。 */
  async list_meta_prefix(prefix: string): Promise<Array<{ key: string; value: string }>> {
    const items = (await this.rpc.call('state_list_meta_prefix', { prefix })).items
    return Array.isArray(items) ? items as Array<{ key: string; value: string }> : []
  }
  /** 删除元数据。 */
  async delete_meta(key: string): Promise<void> {
    await this.rpc.call('state_delete_meta', { key })
  }
  /** 生成用户当前会话 ID。 */
  async session_id_for(user_id: string): Promise<string> {
    return String((await this.rpc.call('state_session_id_for', { userId: user_id })).sessionId ?? `weixin-${user_id}`)
  }
  /** 读取上下文代次。 */
  async context_epoch(user_id: string): Promise<number> {
    return Number((await this.rpc.call('state_context_epoch', { userId: user_id })).epoch ?? 0)
  }
  /** 递增上下文代次。 */
  async bump_context_epoch(user_id: string): Promise<number> {
    return Number((await this.rpc.call('state_bump_context_epoch', { userId: user_id })).epoch ?? 0)
  }
  /** 清除用户路由。 */
  async clear_session_id(user_id: string): Promise<void> {
    await this.rpc.call('state_clear_session', { userId: user_id })
  }
  /** 列出已有路由的用户。 */
  async list_users(): Promise<string[]> {
    const users = (await this.rpc.call('state_list_users')).users
    return Array.isArray(users) ? users.filter((item): item is string => typeof item === 'string') : []
  }
  /** 清空未完成出站队列。 */
  async clear_queue(): Promise<number> {
    return Number((await this.rpc.call('state_clear_queue')).removed ?? 0)
  }
  /** 读取状态服务诊断快照。 */
  async snapshot(): Promise<Json> {
    return this.rpc.call('state_snapshot')
  }
  /** 幂等登记入站投递。 */
  async put_delivery_if_absent(record: Json): Promise<boolean> {
    return (await this.rpc.call('state_put_delivery', { record })).first === true
  }
  /** 读取入站投递。 */
  async get_delivery(delivery_id: string): Promise<Json | undefined> {
    return ((await this.rpc.call('state_get_delivery', { deliveryId: delivery_id })).delivery ?? undefined) as Json | undefined
  }
  /** 读取入站投递的上下文令牌。 */
  async delivery_context_token(delivery_id: string): Promise<string | undefined> {
    const value = (await this.rpc.call('state_delivery_context_token', { deliveryId: delivery_id })).contextToken
    return typeof value === 'string' ? value : undefined
  }
  /** 更新入站投递状态。 */
  async update_delivery(delivery_id: string, status: string, patch?: Json): Promise<boolean> {
    return (await this.rpc.call('state_update_delivery', { deliveryId: delivery_id, status, patch })).updated === true
  }
  /** 列出未完成入站投递。 */
  async list_unfinished_deliveries(limit = 200): Promise<Json[]> {
    const rows = (await this.rpc.call('state_list_unfinished_deliveries', { limit })).deliveries
    return Array.isArray(rows) ? rows as Json[] : []
  }
  /** 检查一批投递是否可提交游标。 */
  async batch_committable(delivery_ids: readonly string[]): Promise<boolean> {
    return (await this.rpc.call('state_batch_committable', { deliveryIds: [...delivery_ids] })).committable === true
  }
  /** 读取最近入站用户。 */
  async latest_user_id(): Promise<string | undefined> {
    const value = (await this.rpc.call('state_latest_user')).userId
    return typeof value === 'string' ? value : undefined
  }
  /** 写入出站队列。 */
  async enqueue_outbox(input: Json): Promise<OutboxRecord> {
    return (await this.rpc.call('state_enqueue_outbox', { input })).outbox as OutboxRecord
  }
  /** 读取指定会话下一条出站消息。 */
  async next_outbox(session_id: string, now?: number): Promise<OutboxRecord | undefined> {
    return ((await this.rpc.call('state_next_outbox', { sessionId: session_id, ...(now === undefined ? {} : { now }) })).outbox ?? undefined) as OutboxRecord | undefined
  }
  /** 读取各会话下一条待发送消息。 */
  async next_outbox_per_session(now?: number): Promise<OutboxRecord[]> {
    const rows = (await this.rpc.call('state_next_outbox_per_session', now === undefined ? {} : { now })).outbox
    return Array.isArray(rows) ? rows as OutboxRecord[] : []
  }
  /** 列出需要恢复的出站消息。 */
  async list_pending_outbox(limit = 500): Promise<OutboxRecord[]> {
    const rows = (await this.rpc.call('state_list_pending_outbox', { limit })).outbox
    return Array.isArray(rows) ? rows as OutboxRecord[] : []
  }
  /** 读取出站消息。 */
  async get_outbox(outbound_id: string): Promise<Json | undefined> {
    return ((await this.rpc.call('state_get_outbox', { outboundId: outbound_id })).outbox ?? undefined) as Json | undefined
  }
  /** 标记出站消息发送中。 */
  async mark_outbox_sending(outbound_id: string): Promise<void> {
    await this.rpc.call('state_mark_outbox_sending', { outboundId: outbound_id })
  }
  /** 标记出站消息已发送。 */
  async mark_outbox_sent(outbound_id: string): Promise<void> {
    await this.rpc.call('state_mark_outbox_sent', { outboundId: outbound_id })
  }
  /** 标记出站消息失败。 */
  async mark_outbox_failed(outbound_id: string, status: string, error: string, next_retry_at?: number): Promise<void> {
    await this.rpc.call('state_mark_outbox_failed', {
      outboundId: outbound_id, status, error, ...(next_retry_at === undefined ? {} : { nextRetryAt: next_retry_at }),
    })
  }
  /** 记录出站消息分段。 */
  async mark_outbox_part_sent(outbound_id: string, index: number): Promise<void> {
    await this.rpc.call('state_mark_outbox_part_sent', { outboundId: outbound_id, index })
  }
  /** 读取停放通知。 */
  async parked_results(limit = 20): Promise<Json[]> {
    const rows = (await this.rpc.call('state_parked_results', { limit })).results
    return Array.isArray(rows) ? rows as Json[] : []
  }
  /** 清理过期停放通知。 */
  async prune_parked_results(max_age_ms: number, now?: number): Promise<number> {
    const result = await this.rpc.call('state_prune_parked_results', { maxAgeMs: max_age_ms, ...(now === undefined ? {} : { now }) })
    return Number(result.removed ?? 0)
  }
  /** 限制待发通知数量。 */
  async trim_pending_notices(session_id: string, keep = 3): Promise<number> {
    const result = await this.rpc.call('state_trim_pending_notices', { sessionId: session_id, keep })
    return Number(result.removed ?? 0)
  }
  /** 记录轮次上下文。 */
  async bind_turn_context(input: Json): Promise<void> {
    await this.rpc.call('state_bind_turn_context', { input })
  }
  /** 读取轮次上下文。 */
  async get_turn_context(session_id: string, turn: number): Promise<{
    delivery_id: string
    user_id: string
    context_token?: string
  } | undefined> {
    return ((await this.rpc.call('state_get_turn_context', { sessionId: session_id, turn })).context ?? undefined) as {
      delivery_id: string
      user_id: string
      context_token?: string
    } | undefined
  }
  /** 读取会话最近一条已处理入站消息。 */
  async latest_delivery_for_session(session_id: string): Promise<DeliveryRecord | undefined> {
    return ((await this.rpc.call('state_latest_delivery_for_session', { sessionId: session_id })).delivery ?? undefined) as DeliveryRecord | undefined
  }
  /** 清理旧轮次上下文。 */
  async prune_turn_context(session_id: string, keep = 20): Promise<void> {
    await this.rpc.call('state_prune_turn_context', { sessionId: session_id, keep })
  }
  /** 读取当前消费者租约。 */
  async get_lease(): Promise<Json | undefined> { return ((await this.rpc.call('state_get_lease')).lease ?? undefined) as Json | undefined }
  /** 原子获取消费者租约。 */
  async try_acquire_lease(input: Json): Promise<boolean> {
    return (await this.rpc.call('state_try_acquire_lease', { input })).acquired === true
  }
  /** 续租。 */
  async heartbeat_lease(owner_id: string): Promise<boolean> {
    return (await this.rpc.call('state_heartbeat_lease', { ownerId: owner_id })).updated === true
  }
  /** 释放租约。 */
  async release_lease(owner_id: string): Promise<void> { await this.rpc.call('state_release_lease', { ownerId: owner_id }) }
}
