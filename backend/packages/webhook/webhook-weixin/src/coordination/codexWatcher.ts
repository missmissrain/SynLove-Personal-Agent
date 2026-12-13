/**
 * 功能：把外部 Codex 已完成任务经微信持久出站通道通知用户。
 * 实现：会话库与 rollout 只由 coding 插件读取；本类负责首次基线、去重和投递。
 * 注册参数：store 为通知水位，push 为通道投递；client 可注入插件传输替身。
 */
import { CodingPluginClient } from '../../../../../../kernel/transport/CodingPluginClient.ts'
import { probe } from '../../../../core/synlove-core/src/diagnostics/Probe.ts'

/** 通道投递回调。 */
export type WatchPush = (user_id: string, text: string) => void | Promise<void>

/** Codex 任务快照由 coding 插件生成。 */
interface ThreadStatus {
  thread_id: string
  workspace: string
  title: string
  status: string
  event_at?: string
  summary: string
}

/** 构造参数由微信连接器提供。 */
export interface CodexWatcherOptions {
  readonly store: any
  readonly push: WatchPush
  readonly poll_ms?: number
  readonly summary_limit?: number
  readonly client?: CodingPluginClient
}

/** Codex 外部任务通知调度器。 */
export class CodexWatcher {
  private readonly store: any
  private readonly push: WatchPush
  private readonly poll_ms: number
  private readonly summary_limit: number
  private client?: CodingPluginClient
  private timer: ReturnType<typeof setInterval> | undefined
  private sweeping = false
  private seeded = false

  /** options 为通知水位、投递及轮询参数；无本地 Codex 数据访问。 */
  constructor(options: CodexWatcherOptions) {
    this.store = options.store
    this.push = options.push
    this.poll_ms = options.poll_ms ?? Number(process.env.DSH_CODEX_WATCH_MS ?? 8000)
    this.summary_limit = options.summary_limit ?? Number(process.env.DSH_CODEX_SUMMARY_LIMIT ?? 1800)
    this.client = options.client
  }

  /** 无参数；启动单一轮询并建立首次基线。 */
  start(): void {
    if (this.timer !== undefined) return
    const timer = setInterval(() => { void this.sweep() }, this.poll_ms)
    timer.unref?.()
    this.timer = timer
    void this.sweep()
  }

  /** 无参数；停止轮询，不操作编码插件进程。 */
  stop(): void {
    if (this.timer !== undefined) clearInterval(this.timer)
    this.timer = undefined
  }

  /** 无参数；执行一轮插件快照读取与去重投递。 */
  async sweep_once(): Promise<void> {
    await this.sweep()
  }

  /** 无参数；仅从插件获取最近会话，按事件指纹通知。 */
  private async sweep(): Promise<void> {
    if (this.sweeping) return
    this.sweeping = true
    try {
      this.client ??= new CodingPluginClient()
      const value = await this.client.call('codex', { action: 'recent_completed', limit: 8,
        summaryLimit: this.summary_limit })
      if (!Array.isArray(value.items)) throw new Error('Codex 快照协议无效')
      const items = value.items as ThreadStatus[]
      if (items.length === 0) return
      for (const item of items) {
        if (item.title.startsWith('[SynLoveTask:')) continue
        const key = 'codex_watch:' + item.thread_id
        const signature = `${item.status}|${item.event_at ?? ''}`
        if (await this.store.get_meta(key) === signature) continue
        await this.store.set_meta(key, signature)
        if (!this.seeded || (item.status !== '已完成' && item.status !== '已中止')) continue
        const name = item.workspace.split(/[\\/]/).filter(Boolean).pop() ?? item.workspace
        const summary = item.status === '已中止' ? '（任务被中止）' : item.summary.slice(0, this.summary_limit)
        const body = [`Codex 任务${item.status}`, `项目：${name}`, `任务：${item.title.slice(0, 80)}`,
          '', '结果：', summary || '（没有取到结果文本）'].join('\n')
        probe('codex-watch', 'notify', { thread_id: item.thread_id, status: item.status,
          event_at: item.event_at })
        for (const user_id of await this.store.list_users()) await this.push(user_id, body)
      }
      this.seeded = true
    } catch (error) {
      probe('codex-watch', 'sweep_failed', { error: String(error) })
    } finally {
      this.sweeping = false
    }
  }
}
