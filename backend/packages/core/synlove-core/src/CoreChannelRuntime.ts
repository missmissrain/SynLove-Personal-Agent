/** 功能：Core按Channels脱敏元数据动态装配会话适配器，平台连接不决定Core就绪。
 * 实现：仅重试登记源站；账号变更先释放旧适配器，Agent始终由Core共享宿主持有。
 * 注册参数：ctx/root为Core上下文及工程根；服务地址和内部鉴权来自统一服务目录。
 */
import type { FiberState, Context, Fiber } from '@deepseek-ai/cordis'
import * as Weixin from '@deepseek-ai/dsh-webhook-weixin'
import * as Qq from '@deepseek-ai/dsh-webhook-qq'
import { service_config } from '../../../../../kernel/registry/ServiceCatalog.ts'
import { ChannelConnectorClient } from '../../../../../kernel/transport/ChannelConnectorClient.ts'

type Adapter = { kind: 'weixin'; config: Weixin.Config } | { kind: 'qq'; config: Qq.Config }
// Cordis 的公开 const enum 没有运行时导出；2 对应 ACTIVE，保留声明类型约束。
const active: FiberState = 2

export class CoreChannelRuntime {
  private readonly ctx: Context
  private readonly root: string
  private readonly controller = new AbortController()
  private readonly adapters = new Map<string, { signature: string; fiber: Fiber }>()
  private timer: ReturnType<typeof setTimeout> | undefined
  private pending: Promise<void> | undefined
  private closed = false

  /** ctx/root为Core作用域与工作目录；构造不发网络请求或读取Channels私有文件。 */
  constructor(ctx: Context, root: string) { this.ctx = ctx; this.root = root }

  /** name/item为平台及元数据；严格限制代理字段，不允许上游地址或机器人凭据。 */
  private adapter_config(name: string, item: any, base: string): Adapter {
    if (!item || item.baseURL !== '/v1/connectors') throw new Error('通道必须使用所属服务代理')
    const provider = process.env.DSH_DEFAULT_PROVIDER, model = process.env.DSH_DEFAULT_MODEL
    if (!provider || !model) throw new Error('Core缺少Models默认路由元数据')
    const common = { workspace_path: this.root, provider, model, agent_preset: 'weixin-lite', base_url: base }
    if (name === 'weixin') {
      if (Object.keys(item).sort().join(',') !== 'baseURL,baseURLEnv,token,tokenEnv'
        || item.baseURLEnv !== 'WEIXIN_ILINK_BASE_URL' || item.tokenEnv !== 'WEIXIN_ILINK_BOT_TOKEN'
        || typeof item.token !== 'string' || !/^[a-f0-9]{64}$/.test(item.token))
        throw new Error('微信代理元数据无效')
      return { kind: 'weixin', config: { ...common, token: item.token } }
    }
    if (Object.keys(item).sort().join(',') !== 'appId,baseURL,clientSecret'
      || typeof item.appId !== 'string' || !item.appId || item.clientSecret !== 'synlove-channel-proxy')
      throw new Error('QQ代理元数据无效')
    return { kind: 'qq', config: { ...common, app_id: item.appId, client_secret: item.clientSecret } }
  }

  /** 无参数；单轮读取、校验全部配置，再按平台独立替换，不并发启动同一适配器。 */
  private async reconcile(): Promise<void> {
    const cfg = service_config('channels')
    const base = cfg.base_url.replace(/\/v1\/?$/, '') + '/v1/connectors'
    const rpc = new ChannelConnectorClient(base, cfg.api_key)
    const snapshot = await rpc.bootstrap(this.controller.signal)
    const desired = new Map<string, Adapter>()
    for (const name of ['weixin', 'qq']) if (snapshot[name] !== undefined)
      desired.set(name, this.adapter_config(name, snapshot[name], base))
    for (const name of ['weixin', 'qq']) {
      if (this.closed) return
      const config = desired.get(name)
      const signature = config ? JSON.stringify(config) : ''
      const old = this.adapters.get(name)
      if (old?.signature === signature && old.fiber.state === active) continue
      if (old) { await old.fiber.dispose(); this.adapters.delete(name) }
      if (!config || this.closed) continue
      const fiber = config.kind === 'weixin' ? this.ctx.plugin(Weixin, config.config) : this.ctx.plugin(Qq, config.config)
      try {
        await fiber
        if (this.closed) { await fiber.dispose(); return }
        this.adapters.set(name, { signature, fiber })
        console.info(`[CoreChannels] ${name} adapter=ready`)
      } catch (error) {
        await fiber.dispose()
        console.error(`[CoreChannels] ${name} adapter=failed errorType=${error instanceof Error ? error.name : 'Error'}`)
      }
    }
  }

  /** 无参数；后台有界轮询同一登记入口，失败明确记录，绝不阻塞Core启动。 */
  start_runtime(): void {
    if (this.pending || this.timer || this.closed) return
    const tick = (): void => {
      this.timer = undefined
      this.pending = this.reconcile().catch(error => {
        if (!this.closed) console.error(`[CoreChannels] adapter=waiting errorType=${error instanceof Error ? error.name : 'Error'}`)
      }).finally(() => {
        this.pending = undefined
        if (!this.closed) this.timer = setTimeout(tick, 5000)
      })
    }
    tick()
  }

  /** 无参数；取消等待并等待在途装配结束，逐一释放通道作用域，不释放共享Agent。 */
  async close_runtime(): Promise<void> {
    this.closed = true
    if (this.timer) clearTimeout(this.timer)
    this.controller.abort()
    await this.pending
    const current = [...this.adapters.values()]
    this.adapters.clear()
    const results = await Promise.allSettled(current.map(item => item.fiber.dispose()))
    if (results.some(item => item.status === 'rejected')) console.error('[CoreChannels] adapter=cleanup_failed')
  }
}
