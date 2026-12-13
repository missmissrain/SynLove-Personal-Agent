/**
 * 功能：处理微信 /opencode 指令、模型降级授权和最终答复。
 * 实现：编码插件持有可取消任务；前两级连通故障才自动降级，第三模型须经用户同意。
 * 注册参数：store 为会话状态接口，push 为持久出站回调，workspace 为已登记工作区。
 */
import { CodingPluginClient } from '../../../../../../kernel/transport/CodingPluginClient.ts'
import { probe } from '../../../../core/synlove-core/src/diagnostics/Probe.ts'

const DEFAULT_MODEL_CHAIN = [
  'opencode-go/deepseek-v4.1-flash',
  'dahuangfen/gpt-5.6-sol',
  'volcengine/deepseek-v4-flash-ga-260731',
]
const CONNECTIVITY_FAILURE = /Cannot connect|ProviderHeaderTimeoutError|AI_APICallError|not supported by any configured account|ECONNREFUSED|ETIMEDOUT|ENOTFOUND|fetch failed|connect timeout|socket hang up|socket connection unexpectedly closed|stream error|ProviderError/i
const APPROVAL_TTL_MS = Number(process.env.DSH_OPENCODE_APPROVAL_TTL_MS ?? 1_800_000)

/** 已解析的 OpenCode 指令。 */
export interface OpencodeCommand {
  readonly action: 'run' | 'stop' | 'status' | 'help' | 'new' | 'yes' | 'no'
  readonly text: string
}

/** text 为微信正文；识别 OpenCode 命令和模型确认。 */
export function parse_opencode_command(text: string): OpencodeCommand | undefined {
  const trimmed = text.trim()
  const lower = trimmed.toLowerCase()
  let rest: string | undefined
  if (lower.startsWith('/opencode')) rest = trimmed.slice(9).trim()
  else if (lower.startsWith('/oc ')) rest = trimmed.slice(3).trim()
  else if (lower === '/oc') rest = ''
  if (rest === undefined) return undefined
  if (!rest) return { action: 'help', text: '' }
  const [head, ...tail] = rest.split(/\s+/)
  const key = (head ?? '').toLowerCase()
  const body = tail.join(' ').trim()
  if (key === 'stop' || key === '停止') return { action: 'stop', text: body }
  if (key === 'status' || key === '状态') return { action: 'status', text: body }
  if (key === 'new' || key === '新开') return { action: 'new', text: body }
  if (key === 'help' || key === '帮助') return { action: 'help', text: body }
  if (key === 'yes' || key === '同意' || key === 'ok') return { action: 'yes', text: body }
  if (key === 'no' || key === '不同意' || key === '不用' || key === '取消') return { action: 'no', text: body }
  return { action: 'run', text: rest }
}

/** 用户授权前保留的任务正文与出站上下文。 */
interface PendingTask { text: string; context_token?: string; asked_at: number }

/** 微信 OpenCode 桥只持有插件任务引用及模型授权状态。 */
export class OpencodeBridge {
  private coding_client?: CodingPluginClient
  private readonly tasks = new Map<string, string>()
  private readonly pending = new Map<string, PendingTask>()
  private readonly approvals = new Map<string, number>()
  private readonly chain: string[]
  private readonly workspace: string
  private readonly store: any
  private readonly push: (user_id: string, session_id: string, text: string, kind: 'progress' | 'assistant' | 'error', context_token?: string) => void | Promise<void>

  /** store/push 为状态和投递接口；server_url 保留旧注入签名，服务地址由插件目录解析。 */
  constructor(
    store: any,
    push: (user_id: string, session_id: string, text: string, kind: 'progress' | 'assistant' | 'error', context_token?: string) => void | Promise<void>,
    server_url?: string,
    workspace?: string,
    client?: CodingPluginClient,
  ) {
    this.store = store
    this.push = push
    void server_url
    this.workspace = workspace ?? process.env.DSH_OPENCODE_WORKSPACE?.trim() ?? process.cwd()
    const configured = process.env.DSH_OPENCODE_MODEL_CHAIN
    this.chain = configured?.trim() ? configured.split(',').map(item => item.trim()).filter(Boolean) : DEFAULT_MODEL_CHAIN
    this.coding_client = client
  }

  /** 无参数；延迟取得插件传输，测试可注入同协议客户端。 */
  private coding(): CodingPluginClient {
    return this.coding_client ??= new CodingPluginClient()
  }

  /** user_id 为微信用户；确认用户的火山授权仍在有效期内。 */
  private has_volcengine_approval(user_id: string): boolean {
    const at = this.approvals.get(user_id)
    if (at === undefined) return false
    if (Date.now() - at > APPROVAL_TTL_MS) { this.approvals.delete(user_id); return false }
    return true
  }

  /** user_id/session_id/command 为微信命令；context_token 为原投递上下文。 */
  async handle(user_id: string, session_id: string, command: OpencodeCommand, context_token?: string): Promise<void> {
    if (command.action === 'help') {
      await this.push(user_id, session_id, [
        'OpenCode：/opencode <任务>；/opencode status；/opencode stop。',
        '前两个模型连接失败后，/opencode yes|no 决定是否切到火山。',
        `工作区：${this.workspace}`, `模型顺序：${this.chain.join(' → ')}`,
      ].join('\n'), 'assistant', context_token)
      return
    }
    if (command.action === 'yes' || command.action === 'no') {
      const waiting = this.pending.get(user_id)
      if (!waiting || Date.now() - waiting.asked_at > APPROVAL_TTL_MS) {
        this.pending.delete(user_id)
        await this.push(user_id, session_id, '（当前没有有效的模型切换请求）', 'error', context_token)
        return
      }
      this.pending.delete(user_id)
      if (command.action === 'no') {
        this.approvals.delete(user_id)
        await this.push(user_id, session_id, '（好，停止切换火山模型）', 'assistant', context_token)
        return
      }
      this.approvals.set(user_id, Date.now())
      const volcanic = this.chain[2]
      if (!volcanic) throw new Error('没有配置第三模型')
      await this.push(user_id, session_id, `（用火山模型 ${volcanic} 继续）`, 'progress', context_token)
      await this.run(user_id, session_id, waiting.text, waiting.context_token ?? context_token, volcanic)
      return
    }
    if (command.action === 'status') {
      const id = await this.job_for(user_id)
      if (!id) await this.push(user_id, session_id, '（当前没有正在运行的 OpenCode 任务）', 'assistant', context_token)
      else {
        const value = await this.coding().call('opencode', { action: 'interactive_status', jobId: id })
        if (value.state === 'done' || value.state === 'failed' || value.state === 'cancelled') {
          this.tasks.delete(user_id)
          await this.store.set_meta('oc_job:' + user_id, '')
        }
        const detail = value.state === 'done' ? value.text : String(value.error ?? '')
        await this.push(user_id, session_id, `（OpenCode 任务 ${id.slice(0, 8)}：${String(value.state)}）${detail ? '\n' + detail : ''}`, 'assistant', context_token)
      }
      return
    }
    if (command.action === 'stop') {
      const stopped = await this.stop(user_id)
      await this.push(user_id, session_id, stopped ? '（已终止当前的 OpenCode 任务）' : '（当前没有正在运行的 OpenCode 任务）', 'assistant', context_token)
      return
    }
    if (await this.job_for(user_id)) {
      await this.push(user_id, session_id, '（已有 OpenCode 任务，先等待结束或发 /opencode stop）', 'error', context_token)
      return
    }
    if (!command.text.trim()) {
      await this.push(user_id, session_id, '（/opencode 后面要跟具体任务）', 'error', context_token)
      return
    }
    const task = command.text.trim()
    if (this.has_volcengine_approval(user_id) && this.chain[2]) {
      await this.run(user_id, session_id, task, context_token, this.chain[2])
      return
    }
    const outcome = await this.try_chain(user_id, session_id, task, context_token, this.chain.slice(0, 2))
    if (outcome === 'connectivity_failed') {
      const volcanic = this.chain[2]
      if (!volcanic) {
        await this.push(user_id, session_id, '（前两个模型无法连接，且没有配置第三模型）', 'error', context_token)
        return
      }
      this.pending.set(user_id, { text: task, context_token, asked_at: Date.now() })
      await this.push(user_id, session_id, [
        '前两个模型均因连接问题失败。', `只剩火山模型：${volcanic}。`,
        '回复 /opencode yes 同意，或 /opencode no 取消；我不会自行切换。',
      ].join('\n'), 'assistant', context_token)
    }
  }

  /** user_id/session_id/task 为待执行任务；models 只含可自动尝试的模型。 */
  private async try_chain(user_id: string, session_id: string, task: string,
    context_token: string | undefined, models: readonly string[]): Promise<'ok' | 'connectivity_failed' | 'failed'> {
    for (const model of models) {
      const result = await this.run(user_id, session_id, task, context_token, model)
      if (result.ok) return 'ok'
      if (!result.connectivity) return 'failed'
      probe('opencode-bridge', 'chain.fallback', { user_id, failed_model: model })
    }
    return 'connectivity_failed'
  }

  /** user_id 为微信用户；取消插件登记的原任务。 */
  async stop(user_id: string): Promise<boolean> {
    const id = await this.job_for(user_id)
    if (!id) return false
    const value = await this.coding().call('opencode', { action: 'interactive_cancel', jobId: id })
    if (value.state !== 'cancelled') return false
    this.tasks.delete(user_id)
    await this.store.set_meta('oc_job:' + user_id, '')
    return true
  }

  /** user_id 为微信用户；取可跨连接器重启恢复的任务 ID。 */
  private async job_for(user_id: string): Promise<string | undefined> {
    const cached = this.tasks.get(user_id)
    if (cached) return cached
    const value = await this.store.get_meta('oc_job:' + user_id)
    return typeof value === 'string' && value ? value : undefined
  }

  /** user_id/session_id/task/model 为本次运行；返回完成与连通故障结论。 */
  private async run(user_id: string, session_id: string, task: string,
    context_token?: string, model?: string): Promise<{ ok: boolean; connectivity: boolean }> {
    const id = crypto.randomUUID().replace(/-/g, '')
    const start = Date.now()
    this.tasks.set(user_id, id)
    await this.store.set_meta('oc_job:' + user_id, id)
    await this.store.set_meta('oc_bridge_window', JSON.stringify({ start, end: 0 }))
    await this.push(user_id, session_id, `（好呀，我让 OpenCode 开始做了～${model ? '模型 ' + model : ''}）`, 'progress', context_token)
    try {
      const started = await this.coding().call('opencode', { action: 'interactive_start', jobId: id,
        workspace: this.workspace, prompt: task, ...model ? { model } : {},
        timeoutSec: Math.max(30, Math.min(3600, Math.round(Number(process.env.DSH_OPENCODE_TIMEOUT_MS ?? 1_800_000) / 1000))),
      })
      if (!started.ok) {
        this.tasks.delete(user_id)
        await this.store.set_meta('oc_job:' + user_id, '')
        await this.store.set_meta('oc_bridge_window', JSON.stringify({ start, end: Date.now() }))
        await this.push(user_id, session_id, `（OpenCode 任务未启动：${started.text}）`, 'error', context_token)
        return { ok: false, connectivity: false }
      }
      for (;;) {
        await new Promise(resolve => setTimeout(resolve, 1500))
        const value = await this.coding().call('opencode', { action: 'interactive_status', jobId: id })
        if (value.state === 'starting' || value.state === 'running') continue
        await this.store.set_meta('oc_bridge_window', JSON.stringify({ start, end: Date.now() }))
        this.tasks.delete(user_id)
        await this.store.set_meta('oc_job:' + user_id, '')
        if (value.state === 'cancelled') return { ok: false, connectivity: false }
        if (value.state === 'done') {
          await this.push(user_id, session_id, value.text || '（OpenCode 任务完成，没有输出内容）', 'assistant', context_token)
          return { ok: true, connectivity: false }
        }
        const detail = String(value.error ?? value.text ?? '').slice(-500)
        const connectivity = CONNECTIVITY_FAILURE.test(detail)
        if (!connectivity) await this.push(user_id, session_id,
          `（OpenCode ${String(value.state)}${detail ? '：' + detail : ''}）`, 'error', context_token)
        return { ok: false, connectivity }
      }
    } catch (error) {
      probe('opencode-bridge', 'run.unknown', { user_id, job_id: id, error: String(error).slice(0, 160) })
      await this.push(user_id, session_id, `（OpenCode 状态暂时无法确认，保留任务 ${id.slice(0, 8)}；可发 /opencode status 查询）`, 'error', context_token)
      return { ok: false, connectivity: false }
    }
  }
}
