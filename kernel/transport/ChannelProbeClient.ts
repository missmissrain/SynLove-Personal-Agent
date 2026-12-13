/** 功能：Core向Channels提交通道探针的有界公共HTTP客户端，不访问Channels日志文件。
 * 实现：最多256条内存缓冲、每批16条、短超时；失败明确计数，不回退到共享私有文件。
 * 注册参数：地址与内部鉴权由ServiceCatalog注入；未登记诊断接收方时不启用转发。
 */
import { service_config } from '../registry/ServiceCatalog.ts'
import { NodeHttpClient } from './NodeHttpClient.cjs'

export class ChannelProbeClient {
  private static readonly items: unknown[] = []
  private static timer: ReturnType<typeof setTimeout> | undefined
  private static busy = false
  private static dropped = 0

  /** row为Core结构化事件；限制单条和缓冲长度，不阻塞会话或在日志中回显正文。 */
  static enqueue_event(row: unknown): void {
    if (!process.env.SYNLOVE_CHANNELS_BASE_URL) return
    if (Buffer.byteLength(JSON.stringify(row), 'utf8') > 8192 || this.items.length >= 256) {
      this.dropped++; this.schedule_flush(); return
    }
    this.items.push(row)
    this.schedule_flush()
  }

  /** 无参数；只保留一个短定时器，不让诊断缓冲延长Core进程寿命。 */
  private static schedule_flush(): void {
    if (this.timer || this.busy) return
    this.timer = setTimeout(() => { this.timer = undefined; void this.flush_events() }, 100)
    this.timer.unref?.()
  }

  /** 无参数；串行提交有界事件，损失事件保留明确计数，不以重复陈旧事件伪造在线证据。 */
  private static async flush_events(): Promise<void> {
    if (this.busy) return
    this.busy = true
    const events = this.items.splice(0, 16)
    try {
      if (events.length) {
        const config = service_config('channels')
        const base = config.base_url.replace(/\/v1\/?$/, '')
        const response = await NodeHttpClient.request(base + '/v1/probes/events', {
          method: 'POST', headers: { 'Content-Type': 'application/json',
            ...(config.api_key ? { Authorization: `Bearer ${config.api_key}` } : {}) },
          body: JSON.stringify({ events }), signal: AbortSignal.timeout(1500),
        })
        if (!response.ok) throw new Error('ChannelProbeRejected')
        const reply = await response.json() as any
        if (reply?.ok !== true || reply.service !== 'channels' || reply.protocol !== 1
          || reply.accepted !== events.length) throw new Error('ChannelProbeInvalidReply')
      }
    } catch { this.dropped += events.length }
    finally {
      this.busy = false
      if (this.dropped) {
        console.error(`[CoreChannelProbe] unavailable dropped=${this.dropped}`)
        this.dropped = 0
      }
      if (this.items.length) this.schedule_flush()
    }
  }
}
