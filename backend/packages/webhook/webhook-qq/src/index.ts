/** 功能：Core的QQ会话适配器，接收Channels持久入站并提交已生成的回复。
 * 实现：共享Agent及人格归Core；令牌、WebSocket、发送重试及出站队列归Channels，状态归Facts。
 * 注册参数：ctx为Core上下文，config为Channels脱敏账号、固定代理入口及Core模型/预设元数据。
 */

import type { Context } from '@deepseek-ai/cordis'
import { NodeHttpClient } from '../../../../../kernel/transport/NodeHttpClient.cjs'
import z from '@deepseek-ai/schemastery'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { brandString } from '@deepseek-ai/dsh-brand'
import type { Agent } from '@deepseek-ai/dsh-agent'
import type { SessionId } from '@deepseek-ai/dsh-session'
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import { defineTool } from '@deepseek-ai/dsh-tools'
import { HarnessSessionHost } from '../../../core/synlove-core/src/session/HarnessSessionHost.ts'
import { probe } from '../../../core/synlove-core/src/diagnostics/Probe.ts'
import { get_shared_memory } from '../../../core/synlove-core/src/memory/sharedMemory.ts'
import { QqChannelGateway as QqGateway } from './QqChannelGateway.ts'
import { QqChannelSender } from './QqChannelSender.ts'
import type { QqSendTarget } from '../../../../../kernel/channels/QqProtocol.ts'
import { QqOutboxClient } from './QqOutboxClient.ts'

/**
 * 共享会话 id（微信和 QQ 单聊共用同一段上下文）。
 *
 * 开关：`DSH_SESSION_SHARED` 非空时启用；具体 id 由微信侧写进
 * `$DSH_HOME/shared-session.txt`（清空上下文时它会跟着代次变），
 * QQ 每次读文件，保证两边始终指向同一个会话。
 * **群聊不参与共享**（`qq-g-...`），否则群里陌生人会和主人混成一段对话。
 */
function shared_session_id(): string {
  if ((process.env.DSH_SESSION_SHARED ?? '').trim() === '') return ''
  const home = process.env.DSH_HOME ?? join(process.env.USERPROFILE ?? '.', '.dsh')
  try {
    return readFileSync(join(home, 'shared-session.txt'), 'utf8').split('\n')[0]?.trim() ?? ''
  } catch {
    return 'main'
  }
}

/** Cordis function-plugin 名称。 */
export const name = 'webhook-qq'

/** 依赖的 Harness 原生服务（缺任一则插件不激活，而不是等第一条消息才炸）。 */
export const inject = ['agents', 'agentPresets', 'sessionPersistence']

/** Core适配配置只消费Channels脱敏元数据，机器人AppSecret始终留在所属服务。 */
export interface Config {
  /** 机器人 AppID（开放平台管理端） */
  app_id: string
  /** 兼容字段名，仅允许固定代理标记，不能传机器人AppSecret。 */
  client_secret: string
  /** Agent 工作目录 */
  workspace_path: string
  /** 模型 provider */
  provider: string
  /** 模型 id */
  model: string
  /** Agent 预设（挂哪些工具/人格） */
  agent_preset?: string
  /** 接口基址 */
  base_url?: string
  /** 订阅 intents 位图（默认 1<<25 群@+单聊） */
  intents?: number
}

/** Schemastery 配置定义。 */
export const Config: z<Config> = z.object({
  app_id: z.string().required(),
  client_secret: z.string().role('secret').required(),
  workspace_path: z.string().required(),
  provider: z.string().required(),
  model: z.string().required(),
  agent_preset: z.string(),
  base_url: z.string(),
  intents: z.number(),
})

/** 一条待回复：本轮累积的正文 + 触发它的消息 id 与目标。 */
interface PendingReply {
  text: string
  msgId?: string
  target: QqSendTarget
}

/** 注册 QQ 通道（生命周期跟随 Cordis effect）。 */
export function apply(ctx: Context, config: Config): void {
  if (!config.app_id.trim()) throw new Error('webhook-qq app_id must be non-empty')
  if (!config.client_secret.trim()) throw new Error('webhook-qq client_secret must be non-empty')
  probe('lifecycle', 'qq.plugin.apply', { app_id: config.app_id, preset: config.agent_preset ?? '', shared_env: process.env.DSH_SESSION_SHARED ?? '', shared_id: shared_session_id() })

  const host = HarnessSessionHost.for_context(ctx, {
    ...config.agent_preset === undefined ? {} : { agent_preset: config.agent_preset },
    workspace_path: config.workspace_path,
    provider: config.provider,
    model: config.model,
  })
  host.assert_capabilities()

  const connector_url = config.base_url
  if (!connector_url) throw new Error('QQ缺少Channels连接器启动元数据')
  const sender = new QqChannelSender(connector_url, config.client_secret)
  /** 每个会话本轮要发出去的内容。 */
  const pending = new Map<string, PendingReply>()
  /** 已经绑定过流监听的会话。 */
  const bound = new WeakSet<object>()
  const stream_disposers: Array<() => void> = []
  ctx.effect(() => () => { for (const dispose of stream_disposers.splice(0)) dispose() })
  let outbox: QqOutboxClient | undefined
  /** 各会话最近一条消息 id（媒体被动回复要用）。 */
  const last_msg = new Map<string, string>()
  /** 已经装过记忆查询工具（timeline 系列 / relation_query）的 agent ctx。 */
  /** 助手回复的落档序号（按会话，保证 id 稳定不重）。 */
  const asst_seq = new Map<string, number>()

  /** 把一条 QQ 消息写进长期记忆时间线（写入由后台链路做，模型只有读工具）。 */
  const record_memory = async (session_id: string, role: 'user' | 'assistant', text: string, stable_id: string): Promise<void> => {
    if (process.env.DSH_TIMELINE_ENABLED === '0') return
    const suite = get_shared_memory()
    if (suite === undefined) return
    try {
      await suite.timeline.append({
        id: stable_id,
        ts: Date.now(),
        role,
        text,
        session_id,
        user_id: session_id,
      })
    } catch (error) {
      probe('memory', 'qq.record_failed', { error: String(error) })
    }
  }

  /** 一轮结束（或被取消）时把积累的正文发回 QQ。 */
  const flush = async (session_id: string): Promise<void> => {
    const item = pending.get(session_id)
    if (item === undefined || item.text.trim() === '') return
    const seq = (asst_seq.get(session_id) ?? 0) + 1
    asst_seq.set(session_id, seq)
    await record_memory(session_id, 'assistant', item.text.trim(), `qq-asst-${session_id}-${seq}`)
    {
      await get_outbox().enqueue_reply(item)
      pending.delete(session_id)
    }
  }

  /** 首次见到某个 agent 时绑定流监听（每个 agent 只绑一次）。 */
  const bind_stream = (agent: { ctx: { on(name: string, listener: (payload: unknown) => void): unknown } }, session_id: string): void => {
    if (bound.has(agent)) return
    bound.add(agent)
    stream_disposers.push(agent.ctx.on('agent/assistant-stream', (payload: unknown) => {
      if ((agent as any)[Symbol.for('synlove.voice.turn')]) return
      if (host.tasks?.is_presenting(session_id)) return
      if ((payload as { agent?: unknown }).agent !== undefined && (payload as { agent?: unknown }).agent !== agent) return
      const frame = (payload as { frame?: { type?: string; chunk?: { type?: string; text?: string } } }).frame
      if (frame?.type !== 'chunk') return
      const chunk = frame.chunk
      if (chunk?.type !== 'text-delta' || typeof chunk.text !== 'string') return
      const item = pending.get(session_id)
      if (item !== undefined) item.text += chunk.text
    }) as () => void)
    stream_disposers.push(agent.ctx.on('agent/turn-stopping', (payload: unknown) => {
      if ((agent as any)[Symbol.for('synlove.voice.turn')]) return
      if (host.tasks?.is_presenting(session_id)) return
      if ((payload as { agent?: unknown }).agent !== undefined && (payload as { agent?: unknown }).agent !== agent) return
      void flush(session_id).catch(error => probe('outbound', 'qq.flush_failed', { error: String(error).slice(0, 160) }))
    }) as () => void)
  }

  /**
   * 取（或建）会话对应的 Agent。
   *
   * 为什么需要重试：上一轮结束后，**后台压缩**还在写同一个 session 文件，
   * 它会占着写句柄；这时新消息进来 `create/resume` 会抛
   * `SessionAlreadyOwnedError: already owned by an active write handle`。
   * 用户看到的就是"我这边刚才没处理成"。所以这里等一会儿再试（最多 45 秒），
   * 压缩一结束就能拿到 Agent，消息不会丢。
   */
  const wait_for_agent = async (session_id: SessionId): Promise<Agent> => {
    const deadline = Date.now() + 45_000
    let last_error: unknown
    while (Date.now() < deadline) {
      const live = host.get_agent(session_id)
      if (live !== undefined) return live
      try {
        return await host.create_agent(session_id)
      } catch (error) {
        last_error = error
        const message = String((error as Error)?.message ?? error)
        if (!/SessionAlreadyOwned|already owned|already exists|正在写入|busy/i.test(message)) throw error
        probe('inbound', 'qq.session_busy', { session_id: String(session_id), retry_ms: 2000 })
        await new Promise(resolve => setTimeout(resolve, 2000))
      }
    }
    throw last_error ?? new Error('会话一直被占用，等不到写入句柄')
  }

  /** 处理一条入站消息：建/恢复会话 → 注入（运行中则插话）。 */
  const handle_event = async (kind: string, data: Record<string, unknown>): Promise<void> => {
    const author = (data.author ?? {}) as { user_openid?: string; id?: string; member_openid?: string }
    const openid = author.user_openid ?? author.member_openid ?? author.id
    const content = typeof data.content === 'string' ? data.content.trim() : ''
    const msg_id = typeof data.id === 'string' ? data.id : undefined
    const group = typeof data.group_openid === 'string' ? data.group_openid : undefined
    if (openid === undefined || content === '') return

    const shared = group === undefined ? shared_session_id() : ''
    const session_id = brandString<SessionId>(shared !== ''
      ? shared
      : `qq-${group === undefined ? openid : `g-${group}-${openid}`}`)
    const target: QqSendTarget = group === undefined ? { userOpenid: openid } : { groupOpenid: group }
    probe('inbound', 'qq.message', { kind, session_id: String(session_id), chars: content.length, group: group !== undefined })
    if (msg_id !== undefined) await record_memory(String(session_id), 'user', content, `qq-${msg_id}`)

    try {
      if ((process.env.DSH_QQ_INGRESS ?? '').toLowerCase() === 'gateway') {
        const configured = process.env.DSH_CHANNEL_GATEWAY_URL?.trim()
        if (!configured) throw new Error('通道网关地址未由 ServiceCatalog 注入')
        const base = configured.replace(/\/$/, '')
        const response = await NodeHttpClient.request(base + '/v1/inbound/qq', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            text: content, sender: openid, session: String(session_id),
            meta: { msgId: msg_id, target },
          }),
        })
        if (!response.ok) {
          const detail = await response.text()
          throw new Error('通道网关入站失败：HTTP ' + response.status + ' ' + detail.slice(0, 120))
        }
        return
      }
      // 共享会话时微信那边可能已经建好同一个 Agent：先取，取不到再建（否则 create 会"已存在"冲突）。
      const agent = await wait_for_agent(session_id)
      // 微信/QQ 共用 Agent scope；每次入站更新当前通道，不能只按 QQ 的会话集合判重。
      const session_key = String(session_id)
      if (msg_id !== undefined) last_msg.set(session_key, msg_id)
      if (!host.tasks) {
      const media_tool = defineTool({
          name: 'send_file',
          description: '把本地图片/视频/语音/文档真正发到当前 QQ 聊天（不是只给路径）。用户说"发我""发过来""截图给我"时用它。',
          parameters: {
            path: { type: 'string', description: '本地文件绝对路径（20MB 以内）' },
          },
          output: {
            schema: {
              type: 'object',
              additionalProperties: false,
              properties: {
                ok: { type: 'boolean', required: true },
                text: { type: 'string', required: true },
              },
            },
            render: (_args: unknown, value: { ok: boolean, text: string }) => [{ type: 'text', text: value.text }],
          },
          async execute(args: { path?: string }) {
            const file = String(args.path ?? '').trim()
            if (file === '') return { ok: false, text: 'path 不能为空' }
            const result = await sender.send_media(target, file, last_msg.get(session_key))
            if (result.ok) return { ok: true, text: `已发送：${file}（${result.mode}）` }
            return { ok: false, text: `发送失败：${result.error ?? '未知错误'}` }
          },
        })
      const current = agent.ctx.tools.get('send_file', agent)
      if (current === undefined) {
        agent.ctx.tools.register(media_tool)
      } else {
        // 注册表保留原定义对象；复用其 effect，仅刷新发送目标与模型可见说明。
        current.description = media_tool.description
        current.parameters = media_tool.parameters
        current.execute = media_tool.execute
      }
      }
      bind_stream(agent as never, String(session_id))
      pending.set(String(session_id), {
        text: pending.get(String(session_id))?.text ?? '',
        ...msg_id === undefined ? {} : { msgId: msg_id },
        target,
      })
      const taskOriginId = host.tasks?.note_input(agent, {
        channel: 'qq', messageId: msg_id ?? `${Date.now()}-${openid}`,
        owner: shared !== '' ? 'shared-household' : `qq:${group ?? ''}:${openid}`,
        target, userId: openid, originalText: content,
      })
      const message = createUserMessage({
        content: [{ type: 'text', text: content }],
        source: { kind: 'plugin', plugin: 'webhook-qq', form: 'notice', summary: 'QQ 消息',
          ...(taskOriginId ? { taskOriginId } : {}) },
      })
      if (host.tasks || agent.status === 'idle') agent.followup(message)
      else agent.steer(message)
    } catch (error) {
      probe('inbound', 'qq.handle_failed', { session_id: String(session_id), error: String(error).slice(0, 160) })
      console.error(`[webhook-qq] 处理消息失败：${String(error).slice(0, 200)}`)
      await sender.send_text(target, '我这边刚才没处理成，稍后再试一次好吗？', msg_id)
    }
  }

  /** 无参数；Core只持有出站协议客户端，队列、重试及平台发送由Channels拥有。 */
  const get_outbox = (): QqOutboxClient => {
    if (!outbox) outbox = new QqOutboxClient(connector_url)
    return outbox
  }

  ctx.effect(() => host.tasks?.register_channel('qq', {
    delivery_status: async (receipt: string) => get_outbox().delivery_status(receipt),
    resolve: async (origin: any) => {
      const current = origin.target.groupOpenid ? origin.sessionId : shared_session_id() || origin.sessionId
      const agent = await wait_for_agent(brandString<SessionId>(current))
      bind_stream(agent as never, current)
      return agent
    },
    send: async (task: any, text: string) => {
      const id = await get_outbox().enqueue_reply({
        text, target: task.origin.target, dedupeKey: `task-${task.id}`,
      })
      return id
    },
  }))

  const gateway = new QqGateway({
    baseUrl: connector_url,
    on_event: (event) => handle_event(event.t, event.d),
    on_health: state => probe('lifecycle', 'qq.subscription.health', { ...state, pid: process.pid }),
    log: (message) => { console.error(`[webhook-qq] ${message}`); probe('lifecycle', 'qq.subscription.log', { message: message.slice(0, 160) }) },
  })
  // 平台连接和唯一发送租约由Channels持有；Core作用域只拥有持久入站订阅。
  ctx.effect(() => {
    gateway.start()
    return () => gateway.stop()
  })
}
