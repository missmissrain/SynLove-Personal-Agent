/** 功能：Core调用Channels协议接口的唯一Node HTTP适配器。
 * 实现：只接受本机连接器固定路径；请求号跨取消保持一致，不重做未确认的发送。
 * 注册参数：base为Channels提供的连接器入口；key默认读取服务目录注入的通道服务鉴权。
 */
import { randomUUID } from 'node:crypto'
import { NodeHttpClient } from './NodeHttpClient.cjs'

export class ChannelConnectorClient {
  private readonly base: string
  private readonly key: string

  /** base为公开通道代理入口；key为内部服务鉴权，不是微信或QQ机器人凭据。 */
  constructor(base: string, key = process.env.SYNLOVE_CHANNELS_API_KEY ?? '') {
    const url = new URL(base)
    if (!['http:', 'https:'].includes(url.protocol) || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)
      || url.username || url.password || url.search || url.hash || !url.pathname.endsWith('/v1/connectors'))
      throw new Error('Channels连接器入口必须由本机服务提供')
    this.base = base.replace(/\/$/, '')
    this.key = key
  }

  /** signal为Core生命周期；读取所属服务脱敏元数据，不访问平台或重试写操作。 */
  async bootstrap(signal?: AbortSignal): Promise<Record<string, any>> {
    const response = await NodeHttpClient.request(this.base + '/bootstrap', {
      headers: this.key ? { Authorization: `Bearer ${this.key}` } : {},
      signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(5000)]) : AbortSignal.timeout(5000),
    })
    if (!response.ok) throw new Error(`Channels启动接口 HTTP ${response.status}`)
    const reply = await response.json() as any
    if (reply?.service !== 'channels' || reply.protocol !== 1 || reply.connectorProtocol !== 1)
      throw new Error('Channels启动协议身份无效')
    return reply
  }

  /** action/args为固定协议操作和正文；signal同时取消HTTP等待及所属协议请求。 */
  async call<T>(action: string, args: Record<string, unknown>, signal?: AbortSignal, timeout = 120_000): Promise<T> {
    const id = randomUUID().replaceAll('-', '')
    const headers = { 'Content-Type': 'application/json', ...(this.key ? { Authorization: `Bearer ${this.key}` } : {}) }
    const cancel = (): void => {
      void NodeHttpClient.request(this.base + '/cancel', { method: 'POST', headers,
        body: JSON.stringify({ id }), signal: AbortSignal.timeout(2000) }).then(response => response.body?.cancel()).catch(() => {})
    }
    signal?.throwIfAborted()
    const deadline = AbortSignal.timeout(timeout)
    const combined = signal ? AbortSignal.any([signal, deadline]) : deadline
    combined.addEventListener('abort', cancel, { once: true })
    try {
      const response = await NodeHttpClient.request(this.base + '/call', {
        method: 'POST', headers, body: JSON.stringify({ id, action, args }), signal: combined,
      })
      if (!response.ok) throw new Error(`Channels协议接口 HTTP ${response.status}`)
      const reply = await response.json() as any
      if (reply?.service !== 'channels' || reply.protocol !== 1 || typeof reply.ok !== 'boolean')
        throw new Error('Channels协议响应身份无效')
      if (!reply.ok) {
        const error = new Error('Channels协议调用失败：' + String(reply.errorType || 'Error')) as Error & {
          retryable?: boolean; rate_limited?: boolean
        }
        if (typeof reply.retryable === 'boolean') error.retryable = reply.retryable
        if (typeof reply.rateLimited === 'boolean') error.rate_limited = reply.rateLimited
        throw error
      }
      return reply.value as T
    } finally { combined.removeEventListener('abort', cancel) }
  }
}
