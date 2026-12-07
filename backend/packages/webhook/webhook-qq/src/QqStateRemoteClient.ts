/**
 * QQ 状态远程客户端：通过统一 HTTP/MCP RPC 访问 Facts 服务。
 * 参数：base_url、api_key、timeout_ms；默认读取统一服务目录。
 * 本类不连接 QQ，不保存本地 outbox 或租约副本。
 */

type Json = Record<string, unknown>
import { service_config } from '../../../../../kernel/registry/ServiceCatalog.ts'
import { ServiceRpcClient } from '../../../../../kernel/transport/ServiceRpcClient.ts'

function normalize_row(row: Json): Json {
  return {
    ...row,
    ...(typeof row.msg_id === 'string' ? { msgId: row.msg_id } : {}),
    ...(Array.isArray(row.sent_parts) ? { sent_parts: row.sent_parts } : { sent_parts: [] }),
  }
}

export class QqStateRemoteClient {
  private readonly rpc: ServiceRpcClient

  /** options 为显式覆盖；默认消费统一目录注入，所有RPC只交公共传输层。 */
  constructor(options: { base_url?: string; api_key?: string; timeout_ms?: number } = {}) {
    const cfg = service_config('facts', options)
    this.rpc = new ServiceRpcClient({ ...cfg, base_url: cfg.base_url.replace(/\/v1$/, '') + '/v1/facts/channels/qq' }, 'facts')
  }

  /** 幂等加入 QQ outbox。 */
  async enqueue(reply: Json): Promise<Json> {
    return normalize_row((await this.rpc.call('qq_enqueue', { reply })).outbox as Json)
  }
  /** 读取待发送 QQ outbox。 */
  async list_pending(limit = 1024): Promise<Json[]> {
    const rows = (await this.rpc.call('qq_list_pending', { limit })).outbox
    return Array.isArray(rows) ? rows.map(row => normalize_row(row as Json)) : []
  }
  /** 记录分段已发送。 */
  async mark_part_sent(id: string, index: number): Promise<void> {
    await this.rpc.call('qq_mark_part_sent', { id, index })
  }
  /** 标记消息成功并从队列删除。 */
  async mark_sent(id: string): Promise<void> { await this.rpc.call('qq_mark_sent', { id }) }
  /** 标记失败并设置下次重试时间。 */
  async mark_failed(id: string, error: string, next_at: number, terminal: boolean): Promise<void> {
    await this.rpc.call('qq_mark_failed', { id, error, nextAt: next_at, terminal })
  }
  /** id 为出站回执；返回 Facts 账本中的投递状态。 */
  async delivery_status(id: string): Promise<{ status: string; error?: string }> {
    return (await this.rpc.call('qq_get', { id })).delivery as { status: string; error?: string }
  }
  /** 原子获取 QQ 网关租约。 */
  async acquire_lease(input: Json): Promise<boolean> {
    return (await this.rpc.call('qq_acquire_lease', input)).acquired === true
  }
  /** 续租 QQ 网关租约。 */
  async heartbeat_lease(owner_id: string): Promise<boolean> {
    return (await this.rpc.call('qq_heartbeat_lease', { ownerId: owner_id })).updated === true
  }
  /** 释放 QQ 网关租约。 */
  async release_lease(owner_id: string): Promise<void> {
    await this.rpc.call('qq_release_lease', { ownerId: owner_id })
  }
}
