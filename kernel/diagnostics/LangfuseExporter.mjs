/**
 * 功能：把 Core 的脱敏观测记录异步发送到 Langfuse ingestion。
 * 实现：Node 原生 fetch + 有界队列；默认关闭，失败只保留本地/Facts 观测。
 * 注册参数：LANGFUSE_PUBLIC_KEY、LANGFUSE_SECRET_KEY、LANGFUSE_BASE_URL，
 * SYNLOVE_LANGFUSE_ENABLED=1 开启；默认地址为 https://cloud.langfuse.com。
 */

export class LangfuseExporter {
  /** 参数 config：enabled/baseURL/公钥环境变量/私钥环境变量/队列上限。 */
  constructor(config = {}) {
    this.config = config && typeof config === 'object' ? config : {}
    this.enabled = this.config.enabled === true || process.env.SYNLOVE_LANGFUSE_ENABLED === '1'
    this.base_url = String(this.config.baseURL ?? process.env.LANGFUSE_BASE_URL ?? 'https://cloud.langfuse.com').replace(/\/+$/, '')
    this.public_key = process.env[String(this.config.publicKeyEnv ?? 'LANGFUSE_PUBLIC_KEY')] ?? ''
    this.secret_key = process.env[String(this.config.secretKeyEnv ?? 'LANGFUSE_SECRET_KEY')] ?? ''
    this.limit = Math.max(10, Math.min(10000, Number(this.config.maxQueue ?? 2048)))
    this.queue = []
    this.pending = undefined
    this.dropped = 0
  }

  /** 参数 record：已脱敏观测记录；加入队列并触发后台发送。 */
  submit(record) {
    if (!this.enabled || !this.public_key || !this.secret_key) return false
    if (this.queue.length >= this.limit) { this.dropped++; return false }
    this.queue.push({ ...record })
    this.start()
    return true
  }

  /** 无参数；启动单写者，避免并发发送和重复请求。 */
  start() {
    if (this.pending || !this.queue.length) return
    this.pending = this.drain().finally(() => { this.pending = undefined; this.start() })
  }

  /** 无参数；批量发送队列，网络错误只计数。 */
  async drain() {
    while (this.queue.length) {
      const rows = this.queue.splice(0, 32)
      const auth = Buffer.from(`${this.public_key}:${this.secret_key}`).toString('base64')
      const batch = rows.map(row => ({
        id: row.eventId,
        type: row.spanId ? 'span-create' : 'event-create',
        body: { ...row, name: row.name ?? row.event ?? 'synlove' },
      }))
      try {
        const response = await fetch(`${this.base_url}/api/public/ingestion`, {
          method: 'POST', redirect: 'error',
          headers: { Authorization: `Basic ${auth}`, 'Content-Type': 'application/json' },
          body: JSON.stringify({ batch }), signal: AbortSignal.timeout(3000),
        })
        if (!response.ok) this.dropped += rows.length
      } catch { this.dropped += rows.length }
    }
  }

  /** 无参数；等待已入队事件发送完毕，供测试和服务退出使用。 */
  async flush() {
    this.start()
    while (this.pending) await this.pending
  }
}
