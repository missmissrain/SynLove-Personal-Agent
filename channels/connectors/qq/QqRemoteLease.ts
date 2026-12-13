/**
 * QQ 远程网关租约：租约裁决完全由 Facts 服务完成。
 * 参数：client 为远程状态客户端，account_id 为 QQ 机器人账号命名空间，stale_ms 为失效窗口。
 */

import { randomUUID } from 'node:crypto'
import { QqStateRemoteClient } from './QqStateRemoteClient.ts'

export class QqRemoteLease {
  private readonly owner_id = randomUUID()
  private readonly started_at = Date.now() - Math.round(process.uptime() * 1000)
  private held = false
  private registered = false
  private timer: ReturnType<typeof setInterval> | undefined

  private readonly client: QqStateRemoteClient
  private readonly account_id: string
  private readonly stale_ms: number

  /** client/account_id/stale_ms为Facts接口、账号及过期毫秒；租约归Channels平台所有。 */
  constructor(client: QqStateRemoteClient, account_id: string, stale_ms = 30000) {
    this.client = client; this.account_id = account_id; this.stale_ms = stale_ms
  }

  /** 无参数；返回最近Facts续约判断，仅当前持有者可以运行平台网关及发送队列。 */
  is_held(): boolean { return this.held }

  /** 向服务端原子申请唯一 QQ 消费者租约。 */
  async acquire_lease(): Promise<boolean> {
    if (this.held) return true
    if (this.registered) this.held = await this.client.heartbeat_lease(this.owner_id)
    if (!this.held) this.held = await this.client.acquire_lease({
      ownerId: this.owner_id,
      pid: process.pid,
      startedAt: this.started_at,
      staleMs: this.stale_ms,
      accountId: this.account_id,
    })
    if (this.held && this.timer === undefined) {
      this.registered = true
      this.timer = setInterval(() => {
        void this.client.heartbeat_lease(this.owner_id).then(ok => {
          if (!ok) this.held = false
        }).catch(() => { this.held = false })
      }, Math.max(1_000, Math.floor(this.stale_ms / 3)))
      this.timer.unref?.()
    }
    return this.held
  }

  /** 释放当前持有者租约。 */
  async release_lease(): Promise<void> {
    if (this.timer !== undefined) {
      clearInterval(this.timer)
      this.timer = undefined
    }
    if (this.registered) await this.client.release_lease(this.owner_id)
    this.held = false
    this.registered = false
  }
}
