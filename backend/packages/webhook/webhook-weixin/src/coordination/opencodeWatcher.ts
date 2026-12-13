/**
 * 功能：把外部 OpenCode 已完成会话经微信持久出站通道通知用户。
 * 实现：编码插件读取 OpenCode 数据库；本类只处理静默期、桥任务排除、去重及投递。
 * 注册参数：store 为通知水位，push 为通道投递，client 可注入插件传输替身。
 */
import { CodingPluginClient } from '../../../../../../kernel/transport/CodingPluginClient.ts'
import { probe } from '../../../../core/synlove-core/src/diagnostics/Probe.ts'

/** 通道投递回调。 */
export type WatchPush = (user_id: string, text: string) => void | Promise<void>

/** 构造参数由微信连接器提供。 */
export interface OpencodeWatcherOptions {
  readonly store: any
  readonly push: WatchPush
  readonly poll_ms?: number
  readonly summary_limit?: number
  readonly idle_ms?: number
  readonly client?: CodingPluginClient
}

/** OpenCode 会话快照由 coding 插件生成。 */
interface SessionRow {
  id: string
  workspace: string
  title: string
  created_at: number
  updated_at: number
  message_id: string
  text: string
  task: string
}

/** OpenCode 外部任务通知调度器。 */
export class OpencodeWatcher {
  private readonly store: any
  private readonly push: WatchPush
  private readonly poll_ms: number
  private readonly summary_limit: number
  private readonly idle_ms: number
  private client?: CodingPluginClient
  private timer: ReturnType<typeof setInterval> | undefined
  private sweeping = false
  private seeded = false

  /** options 为通知水位、投递与节奏参数；不读取 OpenCode 数据文件。 */
  constructor(options: OpencodeWatcherOptions) {
    this.store = options.store
    this.push = options.push
    this.poll_ms = options.poll_ms ?? Number(process.env.DSH_OPENCODE_WATCH_MS ?? 10000)
    this.summary_limit = options.summary_limit ?? Number(process.env.DSH_OPENCODE_SUMMARY_LIMIT ?? 1800)
    this.idle_ms = options.idle_ms ?? Number(process.env.DSH_OPENCODE_IDLE_MS ?? 8000)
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

  /** 无参数；只从插件获取会话快照，按最后助手消息去重。 */
  private async sweep(): Promise<void> {
    if (this.sweeping) return
    this.sweeping = true
    try {
      this.client ??= new CodingPluginClient()
      const value = await this.client.call('opencode', { action: 'recent_completed', limit: 10,
        summaryLimit: this.summary_limit })
      if (!Array.isArray(value.items)) throw new Error('OpenCode 快照协议无效')
      for (const item of value.items as SessionRow[]) {
        if (Date.now() - item.updated_at < this.idle_ms) continue
        if (await this.within_bridge_window(item.created_at)) {
          probe('opencode-watch', 'skip_bridge_session', { session_id: item.id })
          continue
        }
        const key = 'oc_done:' + item.id
        if (await this.store.get_meta(key) === item.message_id) continue
        await this.store.set_meta(key, item.message_id)
        if (!this.seeded || !item.text.trim()) continue
        const task = item.task || item.title
        if (task.startsWith('[SynLoveTask:')) continue
        const name = item.workspace.split(/[\\/]/).filter(Boolean).pop() ?? item.workspace
        const body = ['OpenCode 任务完成', `项目：${name}`, `任务：${task.slice(0, 80)}`,
          '', '结果：', item.text.slice(0, this.summary_limit)].join('\n')
        probe('opencode-watch', 'notify', { session_id: item.id })
        for (const user_id of await this.store.list_users()) await this.push(user_id, body)
      }
      this.seeded = true
    } catch (error) {
      probe('opencode-watch', 'sweep_failed', { error: String(error) })
    } finally {
      this.sweeping = false
    }
  }

  /** created_at 为会话创建时间；读取桥登记窗口以排除微信发起的任务。 */
  private async within_bridge_window(created_at: number): Promise<boolean> {
    const raw = await this.store.get_meta('oc_bridge_window')
    if (!raw) return false
    try {
      const window = JSON.parse(raw) as { start?: number; end?: number }
      const start = window.start ?? 0
      const end = window.end ?? 0
      return created_at >= start - 2000 && (end === 0 || created_at <= end + 15000)
    } catch {
      return false
    }
  }
}
