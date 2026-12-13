/**
 * QQ 远程持久发送队列：通过 QqStateRemoteClient 读写 Facts 服务。
 * 参数：send 为实际 QQ 发送函数；report 为脱敏状态回调；服务端保存唯一权威队列。
 */

import type { QqSendResult, QqSendTarget } from '../../../kernel/channels/QqProtocol.ts'
import { QqStateRemoteClient } from './QqStateRemoteClient.ts'

export interface RemoteQqReply {
  id: string
  target: QqSendTarget
  text: string
  msgId?: string
  attempt: number
  next_at: number
  status: 'pending' | 'failed_terminal'
  sent_parts: number[]
  error?: string
}

export class QqRemoteOutbox {
  private draining = false
  private stopped = false

  private readonly client: QqStateRemoteClient
  private readonly send: (row: RemoteQqReply, mark: (index: number) => void) => Promise<QqSendResult>
  private readonly report: (state: Record<string, unknown>) => void
  private readonly ready: () => boolean

  /** client/send/report为所属Facts客户端、真实发送函数和脱敏阶段回调。 */
  constructor(client: QqStateRemoteClient,
    send: (row: RemoteQqReply, mark: (index: number) => void) => Promise<QqSendResult>,
    report: (state: Record<string, unknown>) => void, ready: () => boolean = () => true) {
    this.client = client; this.send = send; this.report = report; this.ready = ready
  }

  /** 将回复原子加入远程队列，返回远程记录 ID。 */
  async enqueue_reply(reply: { text: string; target: QqSendTarget; msgId?: string; dedupeKey?: string }): Promise<string> {
    const row = await this.client.enqueue(reply as unknown as Record<string, unknown>)
    return String(row.id)
  }

  /** id 为出站回执；查询 Facts 中的投递状态。 */
  delivery_status(id: string) { return this.client.delivery_status(id) }

  /** 串行发送到期消息；同一目标的失败会阻塞其后续消息。 */
  async drain_queue(): Promise<void> {
    if (this.draining || this.stopped) return
    this.draining = true
    const blocked = new Set<string>()
    try {
      for (const raw of await this.client.list_pending()) {
        if (this.stopped || !this.ready()) break
        const row = raw as unknown as RemoteQqReply
        if (row.status === 'failed_terminal') continue
        const target = JSON.stringify(row.target)
        if (blocked.has(target) || row.next_at > Date.now()) {
          blocked.add(target)
          continue
        }
        const marks: Promise<void>[] = []
        const mark = (index: number): void => {
          if (!row.sent_parts.includes(index)) row.sent_parts.push(index)
          marks.push(this.client.mark_part_sent(row.id, index))
        }
        let result: QqSendResult
        try {
          result = await this.send(row, mark)
          await Promise.all(marks)
        } catch (error) {
          result = { ok: false, mode: 'passive', error: error instanceof Error ? error.name : 'Error' }
        }
        if (result.ok) {
          await this.client.mark_sent(row.id)
        } else {
          const attempt = row.attempt + 1
          await this.client.mark_failed(
            row.id,
            result.error ?? '发送失败',
            Date.now() + Math.min(300_000, 5_000 * 2 ** attempt),
            attempt >= 5,
          )
          blocked.add(target)
        }
        this.report({
          outbound_id: row.id,
          ok: result.ok,
          status: result.ok ? 'sent' : row.attempt + 1 >= 5 ? 'failed_terminal' : 'pending',
          attempt: row.attempt + (result.ok ? 0 : 1),
        })
      }
    } finally {
      this.draining = false
    }
  }

  /** 停止接收新发送任务；已在途请求由当前调用自然结束。 */
  stop_queue(): void { this.stopped = true }
}
