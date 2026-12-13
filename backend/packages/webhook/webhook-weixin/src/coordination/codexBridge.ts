/**
 * 功能：处理微信 /codex 指令和最终结果推送。
 * 实现：使用 coding 插件持久任务 ID 查询、取消及续会话；只推最终答复，不启动本机 CLI。
 * 注册参数：store 为会话元数据接口，push 为持久出站回调，workspace 为已登记工作区。
 */
import { CodingPluginClient } from '../../../../../../kernel/transport/CodingPluginClient.ts'
import { probe } from '../../../../core/synlove-core/src/diagnostics/Probe.ts'

/** 向微信持久出站通道投送文本。 */
export type CodexPush = (text: string, kind: 'progress' | 'assistant' | 'error') => void

/** 已解析的 Codex 命令。 */
export interface CodexCommand {
  readonly action: 'run' | 'stop' | 'status' | 'help' | 'new'
  readonly text: string
}

/** text 为微信正文；识别 /codex 指令及动作。 */
export function parse_codex_command(text: string): CodexCommand | undefined {
  const trimmed = text.trim()
  if (!trimmed.toLowerCase().startsWith('/codex')) return undefined
  const rest = trimmed.slice(6).trim()
  if (!rest) return { action: 'help', text: '' }
  const [head, ...tail] = rest.split(/\s+/)
  const key = (head ?? '').toLowerCase()
  const body = tail.join(' ').trim()
  if (key === 'stop' || key === '停止') return { action: 'stop', text: body }
  if (key === 'status' || key === '状态') return { action: 'status', text: body }
  if (key === 'new' || key === '新开') return { action: 'new', text: body }
  if (key === 'help' || key === '帮助') return { action: 'help', text: body }
  return { action: 'run', text: rest }
}

/** 微信 Codex 桥只持有任务引用，进程与结果属于 coding 插件。 */
export class CodexBridge {
  private coding_client?: CodingPluginClient
  private readonly tasks = new Map<string, string>()
  private readonly workspace: string

  /** store/push 为状态及出站依赖；workspace 为服务端登记的目录或别名。 */
  constructor(
    private readonly store: any,
    private readonly push: (user_id: string, session_id: string, text: string, kind: 'progress' | 'assistant' | 'error', context_token?: string) => void | Promise<void>,
    workspace?: string,
    client?: CodingPluginClient,
  ) {
    this.workspace = workspace ?? process.env.DSH_CODEX_WORKSPACE?.trim() ?? process.cwd()
    this.coding_client = client
  }

  /** 无参数；延迟取得插件传输，测试可注入同协议客户端。 */
  private coding(): CodingPluginClient {
    return this.coding_client ??= new CodingPluginClient()
  }

  /** user_id/session_id/command 为微信任务身份与指令；context_token 保持原投递上下文。 */
  async handle(user_id: string, session_id: string, command: CodexCommand, context_token?: string): Promise<void> {
    if (command.action === 'help') {
      await this.push(user_id, session_id, [
        'Codex 远程控制：/codex <任务> 续用线程；/codex new <任务> 新开线程；',
        '/codex status 查看状态；/codex stop 取消任务。', `工作区：${this.workspace}`,
      ].join('\n'), 'assistant', context_token)
      return
    }
    if (command.action === 'status') {
      const id = await this.job_for(user_id)
      if (!id) {
        const thread = await this.thread_for(user_id)
        await this.push(user_id, session_id, `（当前没有正在运行的 Codex 任务${thread ? '；上次线程 ' + thread.slice(0, 8) : ''}）`, 'assistant', context_token)
        return
      }
      await this.report_status(user_id, session_id, id, context_token)
      return
    }
    if (command.action === 'stop') {
      const stopped = await this.stop(user_id)
      await this.push(user_id, session_id, stopped ? '（已终止当前的 Codex 任务）' : '（当前没有正在运行的 Codex 任务）', 'assistant', context_token)
      return
    }
    if (await this.job_for(user_id)) {
      await this.push(user_id, session_id, '（已有 Codex 任务，先等待结束或发 /codex stop）', 'error', context_token)
      return
    }
    if (!command.text.trim()) {
      await this.push(user_id, session_id, '（/codex 后面要跟具体任务）', 'error', context_token)
      return
    }
    if (command.action === 'new') await this.store.set_meta('codex_thread:' + user_id, '')
    await this.run(user_id, session_id, command.text.trim(), context_token)
  }

  /** user_id 为微信用户；按插件回执取消原任务。 */
  async stop(user_id: string): Promise<boolean> {
    const id = await this.job_for(user_id)
    if (!id) return false
    const value = await this.coding().call('codex', { action: 'interactive_cancel', jobId: id })
    if (value.state !== 'cancelled') return false
    this.tasks.delete(user_id)
    await this.store.set_meta('codex_job:' + user_id, '')
    probe('codex', 'stop', { user_id, job_id: id })
    return true
  }

  /** user_id 为微信用户；只反映本实例已确认的运行任务。 */
  is_running(user_id: string): boolean {
    return this.tasks.has(user_id)
  }

  /** user_id 为微信用户；读取上次 Codex 线程 ID。 */
  async thread_for(user_id: string): Promise<string | undefined> {
    const value = await this.store.get_meta('codex_thread:' + user_id)
    return typeof value === 'string' && value ? value : undefined
  }

  /** user_id 为微信用户；读取可跨连接器重启恢复的任务 ID。 */
  private async job_for(user_id: string): Promise<string | undefined> {
    const cached = this.tasks.get(user_id)
    if (cached) return cached
    const value = await this.store.get_meta('codex_job:' + user_id)
    return typeof value === 'string' && value ? value : undefined
  }

  /** user_id/session_id/id 为已提交任务；向用户展示插件当前状态。 */
  private async report_status(user_id: string, session_id: string, id: string, context_token?: string): Promise<void> {
    const value = await this.coding().call('codex', { action: 'interactive_status', jobId: id })
    if (value.state === 'done' && typeof value.threadId === 'string' && value.threadId)
      await this.store.set_meta('codex_thread:' + user_id, value.threadId)
    if (value.state === 'done' || value.state === 'failed' || value.state === 'cancelled') {
      await this.store.set_meta('codex_job:' + user_id, '')
      this.tasks.delete(user_id)
    }
    const detail = value.state === 'done' ? value.text : String(value.error ?? '')
    await this.push(user_id, session_id, `（Codex 任务 ${id.slice(0, 8)}：${String(value.state)}）${detail ? '\n' + detail : ''}`, 'assistant', context_token)
  }

  /** user_id/session_id/task 为一次请求；同一任务 ID 只提交一次并轮询到终态。 */
  private async run(user_id: string, session_id: string, task: string, context_token?: string): Promise<void> {
    const thread = await this.thread_for(user_id)
    const id = crypto.randomUUID().replace(/-/g, '')
    this.tasks.set(user_id, id)
    await this.store.set_meta('codex_job:' + user_id, id)
    try {
      const started = await this.coding().call('codex', { action: 'interactive_start', jobId: id,
        operation: thread ? 'resume' : 'run', workspace: this.workspace,
        ...thread ? { sessionId: thread } : {}, prompt: task,
        timeoutSec: Math.max(30, Math.min(3600, Math.round(Number(process.env.DSH_CODEX_TIMEOUT_MS ?? 1_800_000) / 1000))),
      })
      if (!started.ok) {
        this.tasks.delete(user_id)
        await this.store.set_meta('codex_job:' + user_id, '')
        await this.push(user_id, session_id, `（Codex 任务未启动：${started.text}）`, 'error', context_token)
        return
      }
      for (;;) {
        await new Promise(resolve => setTimeout(resolve, 1500))
        const value = await this.coding().call('codex', { action: 'interactive_status', jobId: id })
        if (value.state === 'running' || value.state === 'starting') continue
        if (typeof value.threadId === 'string' && value.threadId)
          await this.store.set_meta('codex_thread:' + user_id, value.threadId)
        if (value.state === 'done')
          await this.push(user_id, session_id, value.text || '（Codex 任务完成，没有输出内容）', 'assistant', context_token)
        else if (value.state !== 'cancelled')
          await this.push(user_id, session_id, `（Codex ${String(value.state)}：${String(value.error ?? value.text ?? '结果未确认')}）`, 'error', context_token)
        await this.store.set_meta('codex_job:' + user_id, '')
        this.tasks.delete(user_id)
        return
      }
    } catch (error) {
      probe('codex', 'run.unknown', { user_id, job_id: id, error: String(error).slice(0, 160) })
      await this.push(user_id, session_id, `（Codex 状态暂时无法确认，保留任务 ${id.slice(0, 8)}；可发 /codex status 查询）`, 'error', context_token)
    }
  }
}
