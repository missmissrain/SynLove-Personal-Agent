/** 功能：Channels独占QQ鉴权、WebSocket、发送及持久入站对接。
 * 实现：平台事件先提交Facts再推进网关确认；Core停机期间仍可接收，只有成功消费才清正文。
 * 注册参数：config为私有QQ凭据及平台地址，facts为统一登记的Facts RPC端点。
 */
import { EventEmitter } from 'node:events'
import { QqGateway } from './QqGateway.ts'
import { QqTokenProvider } from './QqTokenProvider.ts'
import { QqSender } from './QqSender.ts'
import { ServiceRpcClient } from '../../../kernel/transport/ServiceRpcClient.ts'
import { ChannelProbe } from '../ChannelProbe.ts'
import { NodeHttpClient } from '../../../kernel/transport/NodeHttpClient.cjs'
import { QqStateRemoteClient } from './QqStateRemoteClient.ts'
import { QqRemoteOutbox } from './QqRemoteOutbox.ts'
import { QqRemoteLease } from './QqRemoteLease.ts'
import type { QqSendResult } from '../../../kernel/channels/QqProtocol.ts'

export class QqPlatform {
  private readonly config: { appId: string; clientSecret: string; baseUrl?: string }
  private readonly tokens: QqTokenProvider
  private readonly facts: ServiceRpcClient
  private readonly gateway: QqGateway
  private health = { phase: 'stopped', expires_at: 0 }
  private readonly changes = new EventEmitter()
  private revision = 0
  private readonly state: QqStateRemoteClient
  private readonly outbox: QqRemoteOutbox
  private readonly lease: QqRemoteLease
  private timer: ReturnType<typeof setTimeout> | undefined
  private pending_tick: Promise<void> | undefined
  private wake_again = false
  private closed = false

  /** config/facts为所属服务私有配置；构造不连接平台，不加载Core或第二份会话引擎。 */
  constructor(config: { appId: string; clientSecret: string; baseUrl?: string }, facts: {
    base_url: string; api_key: string; timeout_ms?: number
  }) {
    this.config = config
    this.tokens = new QqTokenProvider(config)
    this.facts = new ServiceRpcClient({ ...facts,
      base_url: facts.base_url.replace(/\/v1\/?$/, '') + '/v1/facts/channels/qq' }, 'facts')
    this.state = new QqStateRemoteClient(facts)
    this.lease = new QqRemoteLease(this.state, config.appId)
    this.outbox = new QqRemoteOutbox(this.state, async row => await this.send_text({
      text: row.text, target: row.target, msgId: row.msgId, sentParts: row.sent_parts, receiptId: row.id,
    }) as QqSendResult, state => ChannelProbe.write_probe('outbound', 'qq.send', state),
    () => this.lease.is_held() && !this.closed)
    this.changes.setMaxListeners(32)
    this.gateway = new QqGateway({ token: () => this.tokens.get(), baseUrl: config.baseUrl,
      on_event: async (event, signal) => {
        const reply = await this.facts.post_json('/events', { action: 'accept', account: config.appId, event }, signal)
        this.check_fact(reply)
        this.changed()
      },
      on_health: state => { this.health = state; this.changed(); ChannelProbe.write_probe('lifecycle', 'qq.health', { ...state, pid: process.pid }) },
      log: () => ChannelProbe.write_probe('lifecycle', 'qq.gateway', { phase: 'diagnostic' }),
    })
  }

  /** 无参数；只启动所属网关，重复Core订阅不产生第二个WebSocket。 */
  start(): { health: { phase: string; expires_at: number } } {
    this.wake_runtime()
    return { health: this.health }
  }

  /** 无参数；仅Channels关闭或更换配置时结束平台连接。 */
  async close(): Promise<void> {
    this.closed = true
    if (this.timer) clearTimeout(this.timer)
    this.gateway.stop()
    this.outbox.stop_queue()
    this.changed()
    await this.pending_tick
    await this.lease.release_lease()
  }

  /** 无参数；唯一租约、平台连接和持久出站队列均在Channels执行，不等待Core在线。 */
  private wake_runtime(): void {
    if (this.closed) return
    if (this.timer) { clearTimeout(this.timer); this.timer = undefined }
    if (this.pending_tick) { this.wake_again = true; return }
    this.pending_tick = (async () => {
      if (!this.lease.is_held()) {
        this.gateway.stop()
        if (!await this.lease.acquire_lease()) return
      }
      if (this.closed) return
      this.gateway.start()
      await this.outbox.drain_queue()
    })().catch(error => {
      this.gateway.stop()
      ChannelProbe.write_probe('lifecycle', 'qq.runtime_waiting', { errorType: error instanceof Error ? error.name : 'Error' })
    }).finally(() => {
      this.pending_tick = undefined
      if (!this.closed) {
        const delay = this.wake_again ? 0 : 5000
        this.wake_again = false
        this.timer = setTimeout(() => { this.timer = undefined; this.wake_runtime() }, delay)
      }
    })
  }

  /** reply为Core或后台通知已生成的信封；先持久入队再唤醒唯一发送循环。 */
  async enqueue_reply(reply: any): Promise<{ id: string }> {
    if (!reply || typeof reply.text !== 'string' || !reply.text.trim() || !reply.target)
      throw new TypeError('QQ outbox arguments')
    const id = await this.outbox.enqueue_reply(reply)
    this.wake_runtime()
    return { id }
  }

  /** id为所属出站记录；回执只从Facts读取，不根据HTTP存活推断送达。 */
  delivery_status(id: string): Promise<{ status: string; error?: string }> {
    if (typeof id !== 'string' || !id) throw new TypeError('QQ receipt id')
    return this.state.delivery_status(id)
  }

  /** 无参数；唤醒等待中的Core订阅，持久内容仍只从Facts读取。 */
  private changed(): void { this.revision++; this.changes.emit('changed') }

  /** reply为Facts回执；身份或业务失败都显式抛错，不把失败当空消息列表。 */
  private check_fact(reply: Record<string, unknown>): any {
    if (reply.ok !== true || reply.service !== 'facts' || reply.protocol !== 1 || !reply.value)
      throw new Error('QQ入站Facts回执无效')
    return reply.value
  }

  /** 无参数；只读查询不进入Facts操作历史队列，防止空轮询不断膨胀历史库。 */
  private async pending(signal?: AbortSignal): Promise<any[]> {
    const reply = await this.facts.get_json('/events?account=' + encodeURIComponent(this.config.appId), signal)
    const value = this.check_fact(reply)
    if (!Array.isArray(value.events)) throw new Error('QQ入站列表无效')
    return value.events
  }

  /** signal为Core订阅取消信号；无事件时等待唤醒，不在内存复制持久队列。 */
  async poll(signal: AbortSignal): Promise<{ events: any[]; health: { phase: string; expires_at: number } }> {
    const revision = this.revision
    let events = await this.pending(signal)
    if (!events.length) {
      await new Promise<void>((resolve, reject) => {
        let timer: ReturnType<typeof setTimeout>
        const clean = (): void => {
          clearTimeout(timer); this.changes.off('changed', done); signal.removeEventListener('abort', abort)
        }
        const done = (): void => { clean(); resolve() }
        const abort = (): void => { clean(); reject(new DOMException('Core subscription canceled', 'AbortError')) }
        this.changes.once('changed', done)
        signal.addEventListener('abort', abort, { once: true })
        timer = setTimeout(done, 20_000)
        if (signal.aborted) abort()
        else if (this.revision !== revision) done()
      })
      events = await this.pending(signal)
    }
    return { events, health: this.health }
  }

  /** id为已由Core接受的一条事件；账号由所属服务配置绑定，调用方不能跨账号确认。 */
  async acknowledge(id: number): Promise<unknown> {
    return this.check_fact(await this.facts.post_json('/events', { action: 'ack', account: this.config.appId, id }))
  }

  /** args含目标、文本、消息ID和已发送分段；平台重试进度在Facts持久化。 */
  async send_text(args: any): Promise<unknown> {
    if (typeof args.text !== 'string' || !args.target || typeof args.target !== 'object' ||
      !Array.isArray(args.sentParts) || args.sentParts.some((part: unknown) => !Number.isSafeInteger(part) || Number(part) < 0) ||
      (args.receiptId !== undefined && typeof args.receiptId !== 'string')) throw new TypeError('QQ send arguments')
    const parts: number[] = [...(args.sentParts || [])]
    const progress = {
      sent_parts: parts, on_sent: async (index: number) => {
        if (!parts.includes(index)) parts.push(index)
        if (args.receiptId) await this.facts.call('qq_mark_part_sent', { id: args.receiptId, index })
        if (args.receiptId && !this.lease.is_held()) throw new Error('QqLeaseLost')
      },
    }
    let result = await QqSender.send_text(this.tokens, args.target, args.text, args.msgId, this.config.baseUrl, progress)
    if (!result.ok && result.mode === 'passive' && /HTTP 400|HTTP 403/.test(result.error || ''))
      result = await QqSender.send_text(this.tokens, args.target, args.text, undefined, this.config.baseUrl, progress)
    return { ...this.safe_result(result), sentParts: parts }
  }

  /** args含会话附件字节及文件名，data是已由管道校验的字节；不打开Core私有路径。 */
  async send_media(args: any): Promise<unknown> {
    if (typeof args.fileName !== 'string' || /[\\/]/.test(args.fileName)) throw new TypeError('media name')
    return this.safe_result(await QqSender.send_media(this.tokens, args.target, args.data, args.fileName,
      args.msgId, this.config.baseUrl))
  }

  /** args为目标、正文及显式召回开关；只有平台已拒绝且返回已知召回码才再投递一次。 */
  async send_official(args: any, signal: AbortSignal): Promise<Record<string, unknown>> {
    if (typeof args.text !== 'string' || !args.text.trim() || typeof args.target?.userOpenid !== 'string'
      || !args.target.userOpenid || typeof args.allowWakeup !== 'boolean') throw new TypeError('QQ official arguments')
    const token = await this.tokens.get()
    const base = this.config.baseUrl || 'https://api.bot.qq.com'
    const url = base + '/v2/users/' + encodeURIComponent(args.target.userOpenid) + '/messages'
    const attempt = async (wakeup: boolean): Promise<{ ok: boolean; id?: string; code?: number; detail: string }> => {
      try {
        const response = await NodeHttpClient.request(url, { method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `QQBot ${token}` },
          body: JSON.stringify({ content: args.text, msg_type: 0, ...(wakeup ? { is_wakeup: true } : {}) }),
          signal: AbortSignal.any([signal, AbortSignal.timeout(30_000)]) })
        let value: any
        try { value = await response.json() } catch { value = {} }
        if (response.ok && typeof value.id === 'string' && value.id)
          return { ok: true, id: value.id, detail: '已发送' }
        return { ok: false, ...(typeof value.code === 'number' ? { code: value.code } : {}),
          detail: 'HTTP ' + response.status }
      } catch (error) {
        if (signal.aborted) throw error
        return { ok: false, detail: error instanceof Error ? error.name : 'NetworkError' }
      }
    }
    let result = await attempt(false)
    let mode = 'active'
    if (!result.ok && args.allowWakeup && [40034100, 40034105, 304003, 304004].includes(result.code ?? -1)) {
      result = await attempt(true)
      mode = result.ok ? 'wakeup' : 'wakeup_failed'
    }
    return { ok: result.ok, mode, detail: result.detail,
      ...(result.ok ? { state: 'delivered', id: result.id } : {}) }
  }

  /** signal为所属请求取消；机器人身份经同一令牌缓存读取，仅返回白名单公开字段。 */
  async bot_status(signal: AbortSignal): Promise<Record<string, unknown>> {
    const result: Record<string, unknown> = { configured: true, appId: this.config.appId }
    try {
      const token = await this.tokens.get()
      const response = await NodeHttpClient.request((this.config.baseUrl || 'https://api.bot.qq.com') + '/users/@me', {
        headers: { Authorization: `QQBot ${token}` }, signal: AbortSignal.any([signal, AbortSignal.timeout(10_000)]) })
      if (!response.ok) throw new Error('QQ identity unavailable')
      const info = await response.json() as any
      result.bot = Object.fromEntries(['id', 'username', 'avatar', 'share_url']
        .filter(key => typeof info[key] === 'string').map(key => [key, info[key]]))
    } catch (error) {
      if (signal.aborted) throw error
      result.error = 'QQ官方机器人状态暂不可用'
    }
    return result
  }

  /** value为平台发送回执；只保留状态和官方消息ID，错误正文不跨服务回传。 */
  private safe_result(value: any): any {
    return { ok: value.ok === true, mode: value.mode, ...(value.id ? { id: value.id } : {}),
      ...(value.ok ? {} : { error: String(value.error || '').match(/HTTP \d{3}/)?.[0] || 'QQ平台发送失败' }) }
  }
}
