/** 功能：Core独立拥有共享Agent、通用工具、观测及语音回合入口。
 * 实现：通道配置为空也能启动；只经服务适配器访问记忆/事实，平台生命周期不控制Agent释放。
 * 注册参数：ctx为Core根上下文，root为工程根；primaryAgent端口必须由服务目录显式注入。
 */
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { Context } from '@deepseek-ai/cordis'
import { ObservationRecorder } from '@deepseek-ai/dsh-llm'
import { HarnessSessionHost } from './session/HarnessSessionHost.ts'
import { MemoryRemoteClient } from './memory/memoryRemoteClient.ts'
import { get_shared_memory, set_shared_memory } from './memory/sharedMemory.ts'
import { ProfileContext } from './memory/ProfileContext.ts'
import { register_timeline_tools } from './memory/timelineTools.ts'
import { register_graph_tools } from './memory/graphTools.ts'
import { register_notebook_tools } from './notebook/NotebookTools.ts'
import { register_notify_tools } from './notifications/NotifyTools.ts'
import { register_bridge_result_tools } from './coding/BridgeResultTools.ts'
import { register_bridge_session_tools } from './coding/BridgeSessionTools.ts'
import { create_notify_settings } from './notifications/NotifySettings.ts'
import { StateRemoteClient } from './state/StateRemoteClient.ts'
import { VoiceTurnBridge } from './VoiceTurnBridge.ts'
import { CoreChannelRuntime } from './CoreChannelRuntime.ts'

export class CoreConversationRuntime {
  private readonly ctx: Context
  private readonly root: string
  private readonly host: HarnessSessionHost
  private bridge: VoiceTurnBridge | undefined
  private readonly disposers: Array<() => void> = []
  private readonly bound = new WeakSet<object>()
  private profile: ProfileContext | undefined
  private channels: CoreChannelRuntime | undefined

  /** ctx/root为Core上下文及部署根；构造不读取通道凭据或启动平台连接。 */
  constructor(ctx: Context, root: string) {
    if (!root || !process.env.DSH_DEFAULT_PROVIDER || !process.env.DSH_DEFAULT_MODEL)
      throw new Error('Core通用运行时缺少根目录或Models元数据')
    this.ctx = ctx
    this.root = root
    this.host = HarnessSessionHost.for_context(ctx, { workspace_path: root,
      provider: process.env.DSH_DEFAULT_PROVIDER, model: process.env.DSH_DEFAULT_MODEL, agent_preset: 'weixin-lite' })
  }

  /** 无参数；按需共享服务适配器，不创建本地记忆库或第二套存储。 */
  private memory_suite(): { timeline: MemoryRemoteClient; graph: MemoryRemoteClient } {
    let suite = get_shared_memory()
    if (!suite) { const memory = new MemoryRemoteClient(); suite = { timeline: memory, graph: memory }; set_shared_memory(suite) }
    return suite
  }

  /** child为Agent工具上下文，worker表示执行角色；各入口复用幂等注册器。 */
  private mount_tools(child: Context, worker = false): void {
    const suite = this.memory_suite()
    if (process.env.DSH_TIMELINE_ENABLED !== '0') register_timeline_tools(child, suite.timeline)
    register_graph_tools(child, suite.graph)
    register_notebook_tools(child)
    if (worker || !this.host.tasks) {
      const state = new StateRemoteClient()
      register_notify_tools(child, create_notify_settings(state))
      register_bridge_result_tools(child, state)
      register_bridge_session_tools(child)
    }
  }

  /** agent为Core共享会话；只安装通用工具与画像，不绑定任一平台的出站回调。 */
  private bind_agent(agent: any): void {
    if (this.bound.has(agent)) return
    this.mount_tools(agent.ctx)
    if (!this.profile) this.profile = new ProfileContext(this.memory_suite().graph)
    const profile = this.profile
    agent.ctx.systemPrompt.section({ name: 'synlove:profile-digest', order: 99990,
      text: () => profile.current() || '【主人画像】正在读取。' })
    if (!profile.current()) void profile.refresh().catch(error => {
      console.error(`[CoreProfile] refresh=failed errorType=${error instanceof Error ? error.name : 'Error'}`)
    })
    if (this.host.tasks) agent.tasks = this.host.tasks
    this.bound.add(agent)
  }

  /** 无参数；共享会话ID由Core持有，用户未启用通道时仍可由语音/文本桥访问。 */
  private async resolve_agent(): Promise<any> {
    const home = process.env.DSH_HOME
    if (!home) throw new Error('Core未登记会话目录')
    const path = join(home, 'shared-session.txt')
    const id = existsSync(path) ? readFileSync(path, 'utf8').split('\n')[0]!.trim() : 'main'
    const agent = this.host.get_agent(id as never) ?? await this.host.resume_agent(id as never)
    this.bind_agent(agent)
    return agent
  }

  /** 无参数；接管全局观测及已登记语音桥，不以微信/QQ配置决定Core能力。 */
  async start_runtime(): Promise<void> {
    this.host.assert_capabilities()
    this.memory_suite()
    const setup = (agent: any): void => this.bind_agent(agent)
    this.host.agent_setup = setup
    this.disposers.push(() => { if (this.host.agent_setup === setup) this.host.agent_setup = undefined })
    this.disposers.push(
      this.ctx.on('session/event', (session, event) => {
        try { ObservationRecorder.observe_event(String(session.id), event) } catch { /* 观测不阻断会话。 */ }
        // 压缩包发送会话扩展事件；公开SessionEvent枚举尚未收录该运行时类型。
        if (String(event.type) === 'compaction/end' && this.profile) void this.profile.refresh().catch(error => {
          console.error(`[CoreProfile] refresh=failed errorType=${error instanceof Error ? error.name : 'Error'}`)
        })
      }),
      this.ctx.on('session/disposed', session => ObservationRecorder.forget_session(String(session.id))),
    )
    if (this.host.tasks) {
      const tasks = this.host.tasks
      const setup_worker = (child: Context): void => this.mount_tools(child, true)
      tasks.worker_setup = setup_worker
      this.disposers.push(() => { if (tasks.worker_setup === setup_worker) tasks.worker_setup = undefined })
    }
    if (!process.env.SYNLOVE_PRIMARY_AGENT_PORT) throw new Error('Core语音入口未登记')
    const path = join(this.root, 'prompts/VoiceInteraction.md')
    const prompt = existsSync(path) ? readFileSync(path, 'utf8') : ''
    this.bridge = new VoiceTurnBridge(async () => {
      if (!prompt.trim()) throw new Error('Core语音提示词未配置')
      return this.resolve_agent()
    }, prompt)
    await this.bridge.start_bridge()
    this.channels = new CoreChannelRuntime(this.ctx, this.root)
    this.channels.start_runtime()
  }

  /** 无参数；只关闭Core通用入口和观测，会话释放统一由根作用域的唯一Host负责。 */
  async close_runtime(): Promise<void> {
    this.bridge?.stop_bridge()
    await this.channels?.close_runtime()
    for (const dispose of this.disposers.splice(0)) dispose()
  }
}
