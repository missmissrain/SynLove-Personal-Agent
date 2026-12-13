/** 功能：Channels所属Node协议进程，只经标准输入接收配置和固定通道操作。
 * 实现：凭据留在本进程；JSON行响应与标准错误分离；并发有界，支持按请求号取消。
 * 注册参数：无需监听端口，configure由父Channels服务通过私有管道提交；Node>=24。
 */
import { createInterface } from 'node:readline'
import { pathToFileURL } from 'node:url'
import { WeixinTransport } from './weixin/WeixinTransport.ts'
import { QqPlatform } from './qq/QqPlatform.ts'

export class ConnectorNode {
  private weixin: WeixinTransport | undefined
  private qq: QqPlatform | undefined
  private readonly active = new Map<string, AbortController>()
  private readonly replies = new Map<string, { at: number, text: string }>()

  /** 无参数；读取父进程的私有JSON行，EOF时取消全部操作并结束进程。 */
  run_stdio(): void {
    const lines = createInterface({ input: process.stdin, crlfDelay: Infinity })
    lines.on('line', line => { void this.handle_line(line) })
    lines.on('close', () => {
      for (const controller of this.active.values()) controller.abort()
      this.active.clear()
      void this.qq?.close().catch(() => { process.stderr.write('QQ connector cleanup failed\n') })
    })
  }

  /** line为一个完整管道消息；只报告错误分类，不回显配置、正文或凭据。 */
  private async handle_line(line: string): Promise<void> {
    let id = ''
    try {
      const message = JSON.parse(line)
      if (!message || typeof message.id !== 'string' || !/^[a-zA-Z0-9_-]{1,100}$/.test(message.id))
        throw new TypeError('request id')
      id = message.id
      if (message.action === 'cancel') {
        this.active.get(message.target)?.abort()
        return
      }
      if (this.replies.has(id)) {
        process.stdout.write(this.replies.get(id)!.text)
        return
      }
      if (this.active.has(id) || this.active.size >= 16) throw new Error('ConnectorBusy')
      const controller = new AbortController()
      this.active.set(id, controller)
      try {
        const value = await this.dispatch(message.action, message.args, controller.signal)
        this.reply(id, { ok: true, value: value ?? null })
      } catch (error) {
        const failure = error as { name?: string; retryable?: boolean; rate_limited?: boolean }
        this.reply(id, { ok: false, errorType: failure.name || 'Error',
          ...(typeof failure.retryable === 'boolean' ? { retryable: failure.retryable } : {}),
          ...(typeof failure.rate_limited === 'boolean' ? { rateLimited: failure.rate_limited } : {}) })
      } finally { this.active.delete(id) }
    } catch (error) {
      this.reply(id, { ok: false, errorType: error instanceof SyntaxError ? 'InvalidJson' : 'InvalidRequest' })
    }
  }

  /** id为内部请求号；value为脱敏协议回执，短期缓存只合并同进程重复请求，不承诺跨重启去重。 */
  private reply(id: string, value: Record<string, unknown>): void {
    const text = JSON.stringify({ id, ...value }) + '\n'
    const now = Date.now()
    for (const [key, item] of this.replies) if (now - item.at > 120_000) this.replies.delete(key)
    while (this.replies.size >= 64) this.replies.delete(this.replies.keys().next().value!)
    if (id && text.length <= 65536) this.replies.set(id, { at: now, text })
    process.stdout.write(text)
  }

  /** action/args为固定操作及参数；signal由父进程取消，不接受任意方法名执行。 */
  private async dispatch(action: string, args: any, signal: AbortSignal): Promise<unknown> {
    if (action === 'shutdown') {
      await this.qq?.close()
      this.qq = undefined
      return { closed: true }
    }
    if (action === 'configure') {
      if (!args || typeof args !== 'object') throw new TypeError('configuration')
      this.weixin = args.weixin ? new WeixinTransport(args.weixin) : undefined
      await this.qq?.close()
      this.qq = args.qq ? new QqPlatform(args.qq, args.facts) : undefined
      this.qq?.start()
      return { ready: true, weixin: Boolean(this.weixin), qq: Boolean(this.qq) }
    }
    if (action.startsWith('qq.')) {
      if (!this.qq) throw new Error('QqNotConfigured')
      switch (action) {
        case 'qq.start': return this.qq.start()
        case 'qq.poll': return this.qq.poll(signal)
        case 'qq.ack': return this.qq.acknowledge(args.id)
        case 'qq.send_text': return this.qq.send_text(args)
        case 'qq.send_media': return this.qq.send_media(this.decode_data(args))
        case 'qq.send_official': return this.qq.send_official(args, signal)
        case 'qq.bot_status': return this.qq.bot_status(signal)
        case 'qq.enqueue': return this.qq.enqueue_reply(args.reply)
        case 'qq.delivery_status': return this.qq.delivery_status(args.id)
        default: throw new Error('UnknownConnectorAction')
      }
    }
    if (!this.weixin) throw new Error('WeixinNotConfigured')
    switch (action) {
      case 'weixin.get_updates':
        if (typeof args?.cursor !== 'string') throw new TypeError('cursor')
        return this.weixin.get_updates(args.cursor, signal)
      case 'weixin.send_message_with_retry': return this.weixin.send_message_with_retry(args, signal)
      case 'weixin.notify_start': return this.weixin.notify_start(signal)
      case 'weixin.notify_stop': return this.weixin.notify_stop(signal)
      case 'weixin.download_media': return { dataBase64: (await this.weixin.download_media(args, signal)).toString('base64') }
      case 'weixin.send_image': return this.weixin.send_image(this.decode_data(args), signal)
      default: throw new Error('UnknownConnectorAction')
    }
  }

  /** args为带规范Base64正文的媒体参数；只在所属协议进程还原字节。 */
  private decode_data(args: any): any {
    if (!args || typeof args.dataBase64 !== 'string') throw new TypeError('media data')
    const data = Buffer.from(args.dataBase64, 'base64')
    if (data.toString('base64') !== args.dataBase64) throw new TypeError('media encoding')
    const { dataBase64: _raw, ...rest } = args
    return { ...rest, data }
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  new ConnectorNode().run_stdio()
