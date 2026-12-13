/** 功能：Core订阅Channels已持久接收的QQ事件，不持有平台令牌或WebSocket。
 * 实现：单订阅循环、显式取消与代次保护；Core接收完成后才向所属服务确认。
 * 注册参数：baseUrl为Channels代理入口，on_event为Core会话接收函数；故障退避最多5秒。
 */
import { ChannelConnectorClient } from '../../../../../kernel/transport/ChannelConnectorClient.ts'

export interface QqGatewayEvent { readonly t: string; readonly d: Record<string, unknown> }
export interface QqGatewayOptions {
  readonly baseUrl: string
  readonly on_event: (event: QqGatewayEvent) => void | Promise<void>
  readonly on_health?: (state: { phase: string; expires_at: number }) => void
  readonly log?: (message: string) => void
}

export class QqChannelGateway {
  private readonly options: QqGatewayOptions
  private readonly rpc: ChannelConnectorClient
  private controller: AbortController | undefined
  private generation = 0

  /** options为订阅入口和Core回调；不接受token回调或平台API地址。 */
  constructor(options: QqGatewayOptions) {
    this.options = options
    this.rpc = new ChannelConnectorClient(options.baseUrl)
  }

  /** 无参数；幂等启动一个Core订阅，不创建第二个平台消费者。 */
  start(): void {
    if (this.controller && !this.controller.signal.aborted) return
    this.controller = new AbortController()
    void this.run_loop(++this.generation, this.controller.signal)
  }

  /** 无参数；只停止Core订阅，Channels仍可将平台事件持久入Facts。 */
  stop(): void {
    this.generation++
    this.controller?.abort()
    this.controller = undefined
    this.options.on_health?.({ phase: 'stopped', expires_at: Date.now() })
  }

  /** generation/signal属于本次订阅；拒绝旧代次事件回调和确认，不自行重做发送。 */
  private async run_loop(generation: number, signal: AbortSignal): Promise<void> {
    const live = (): boolean => generation === this.generation && !signal.aborted
    let started = false, failures = 0
    while (live()) {
      try {
        if (!started) { await this.rpc.call('qq.start', {}, signal); started = true }
        const result = await this.rpc.call<{ events: Array<{ id: number; event: QqGatewayEvent }>;
          health: { phase: string; expires_at: number } }>('qq.poll', {}, signal, 30_000)
        if (!live()) return
        if (!Array.isArray(result?.events) || typeof result.health?.phase !== 'string') throw new Error('QQ订阅回执无效')
        this.options.on_health?.(result.health)
        for (const row of result.events) {
          if (!live()) return
          if (!Number.isSafeInteger(row.id) || row.id <= 0 || typeof row.event?.t !== 'string' || !row.event.d)
            throw new Error('QQ入站事件无效')
          await this.options.on_event(row.event)
          if (!live()) return
          await this.rpc.call('qq.ack', { id: row.id }, signal)
        }
        failures = 0
      } catch (error) {
        if (!live()) return
        started = false
        this.options.on_health?.({ phase: 'reconnecting', expires_at: Date.now() + 30_000 })
        this.options.log?.('Channels订阅失败：' + (error instanceof Error ? error.name : 'Error'))
        await new Promise<void>(resolve => {
          const done = (): void => { clearTimeout(timer); signal.removeEventListener('abort', done); resolve() }
          const timer = setTimeout(done, Math.min(5000, 250 * 2 ** Math.min(++failures, 5)))
          signal.addEventListener('abort', done, { once: true })
          if (signal.aborted) done()
        })
      }
    }
  }
}
