import { NodeHttpClient } from '../../../../../../kernel/transport/NodeHttpClient.cjs';
import z from '@deepseek-ai/schemastery';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { brandString } from '@deepseek-ai/dsh-brand';
import { createUserMessage } from '@deepseek-ai/dsh-llm';
import { defineTool } from '@deepseek-ai/dsh-tools';
import { HarnessSessionHost } from '../../../../core/synlove-core/lib/types/session/HarnessSessionHost.js';
import { probe } from '../../../../core/synlove-core/lib/types/diagnostics/Probe.js';
import { get_shared_memory } from '../../../../core/synlove-core/lib/types/memory/sharedMemory.js';
import { QqChannelGateway as QqGateway } from './QqChannelGateway.js';
import { QqChannelSender } from './QqChannelSender.js';
import { QqOutboxClient } from './QqOutboxClient.js';
function shared_session_id() {
    if ((process.env.DSH_SESSION_SHARED ?? '').trim() === '') return '';
    const home = process.env.DSH_HOME ?? join(process.env.USERPROFILE ?? '.', '.dsh');
    try {
        return readFileSync(join(home, 'shared-session.txt'), 'utf8').split('\n')[0]?.trim() ?? '';
    } catch  {
        return 'main';
    }
}
export const name = 'webhook-qq';
export const inject = [
    'agents',
    'agentPresets',
    'sessionPersistence'
];
export const Config = z.object({
    app_id: z.string().required(),
    client_secret: z.string().role('secret').required(),
    workspace_path: z.string().required(),
    provider: z.string().required(),
    model: z.string().required(),
    agent_preset: z.string(),
    base_url: z.string(),
    intents: z.number()
});
export function apply(ctx, config) {
    if (!config.app_id.trim()) throw new Error('webhook-qq app_id must be non-empty');
    if (!config.client_secret.trim()) throw new Error('webhook-qq client_secret must be non-empty');
    probe('lifecycle', 'qq.plugin.apply', {
        app_id: config.app_id,
        preset: config.agent_preset ?? '',
        shared_env: process.env.DSH_SESSION_SHARED ?? '',
        shared_id: shared_session_id()
    });
    const host = HarnessSessionHost.for_context(ctx, {
        ...config.agent_preset === undefined ? {} : {
            agent_preset: config.agent_preset
        },
        workspace_path: config.workspace_path,
        provider: config.provider,
        model: config.model
    });
    host.assert_capabilities();
    const connector_url = config.base_url;
    if (!connector_url) throw new Error('QQ缺少Channels连接器启动元数据');
    const sender = new QqChannelSender(connector_url, config.client_secret);
    const pending = new Map();
    const bound = new WeakSet();
    const stream_disposers = [];
    ctx.effect(()=>()=>{
            for (const dispose of stream_disposers.splice(0))dispose();
        });
    let outbox;
    const last_msg = new Map();
    const asst_seq = new Map();
    const record_memory = async (session_id, role, text, stable_id)=>{
        if (process.env.DSH_TIMELINE_ENABLED === '0') return;
        const suite = get_shared_memory();
        if (suite === undefined) return;
        try {
            await suite.timeline.append({
                id: stable_id,
                ts: Date.now(),
                role,
                text,
                session_id,
                user_id: session_id
            });
        } catch (error) {
            probe('memory', 'qq.record_failed', {
                error: String(error)
            });
        }
    };
    const flush = async (session_id)=>{
        const item = pending.get(session_id);
        if (item === undefined || item.text.trim() === '') return;
        const seq = (asst_seq.get(session_id) ?? 0) + 1;
        asst_seq.set(session_id, seq);
        await record_memory(session_id, 'assistant', item.text.trim(), `qq-asst-${session_id}-${seq}`);
        {
            await get_outbox().enqueue_reply(item);
            pending.delete(session_id);
        }
    };
    const bind_stream = (agent, session_id)=>{
        if (bound.has(agent)) return;
        bound.add(agent);
        stream_disposers.push(agent.ctx.on('agent/assistant-stream', (payload)=>{
            if (agent[Symbol.for('synlove.voice.turn')]) return;
            if (host.tasks?.is_presenting(session_id)) return;
            if (payload.agent !== undefined && payload.agent !== agent) return;
            const frame = payload.frame;
            if (frame?.type !== 'chunk') return;
            const chunk = frame.chunk;
            if (chunk?.type !== 'text-delta' || typeof chunk.text !== 'string') return;
            const item = pending.get(session_id);
            if (item !== undefined) item.text += chunk.text;
        }));
        stream_disposers.push(agent.ctx.on('agent/turn-stopping', (payload)=>{
            if (agent[Symbol.for('synlove.voice.turn')]) return;
            if (host.tasks?.is_presenting(session_id)) return;
            if (payload.agent !== undefined && payload.agent !== agent) return;
            void flush(session_id).catch((error)=>probe('outbound', 'qq.flush_failed', {
                    error: String(error).slice(0, 160)
                }));
        }));
    };
    const wait_for_agent = async (session_id)=>{
        const deadline = Date.now() + 45_000;
        let last_error;
        while(Date.now() < deadline){
            const live = host.get_agent(session_id);
            if (live !== undefined) return live;
            try {
                return await host.create_agent(session_id);
            } catch (error) {
                last_error = error;
                const message = String(error?.message ?? error);
                if (!/SessionAlreadyOwned|already owned|already exists|正在写入|busy/i.test(message)) throw error;
                probe('inbound', 'qq.session_busy', {
                    session_id: String(session_id),
                    retry_ms: 2000
                });
                await new Promise((resolve)=>setTimeout(resolve, 2000));
            }
        }
        throw last_error ?? new Error('会话一直被占用，等不到写入句柄');
    };
    const handle_event = async (kind, data)=>{
        const author = data.author ?? {};
        const openid = author.user_openid ?? author.member_openid ?? author.id;
        const content = typeof data.content === 'string' ? data.content.trim() : '';
        const msg_id = typeof data.id === 'string' ? data.id : undefined;
        const group = typeof data.group_openid === 'string' ? data.group_openid : undefined;
        if (openid === undefined || content === '') return;
        const shared = group === undefined ? shared_session_id() : '';
        const session_id = brandString(shared !== '' ? shared : `qq-${group === undefined ? openid : `g-${group}-${openid}`}`);
        const target = group === undefined ? {
            userOpenid: openid
        } : {
            groupOpenid: group
        };
        probe('inbound', 'qq.message', {
            kind,
            session_id: String(session_id),
            chars: content.length,
            group: group !== undefined
        });
        if (msg_id !== undefined) await record_memory(String(session_id), 'user', content, `qq-${msg_id}`);
        try {
            if ((process.env.DSH_QQ_INGRESS ?? '').toLowerCase() === 'gateway') {
                const configured = process.env.DSH_CHANNEL_GATEWAY_URL?.trim();
                if (!configured) throw new Error('通道网关地址未由 ServiceCatalog 注入');
                const base = configured.replace(/\/$/, '');
                const response = await NodeHttpClient.request(base + '/v1/inbound/qq', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json'
                    },
                    body: JSON.stringify({
                        text: content,
                        sender: openid,
                        session: String(session_id),
                        meta: {
                            msgId: msg_id,
                            target
                        }
                    })
                });
                if (!response.ok) {
                    const detail = await response.text();
                    throw new Error('通道网关入站失败：HTTP ' + response.status + ' ' + detail.slice(0, 120));
                }
                return;
            }
            const agent = await wait_for_agent(session_id);
            const session_key = String(session_id);
            if (msg_id !== undefined) last_msg.set(session_key, msg_id);
            if (!host.tasks) {
                const media_tool = defineTool({
                    name: 'send_file',
                    description: '把本地图片/视频/语音/文档真正发到当前 QQ 聊天（不是只给路径）。用户说"发我""发过来""截图给我"时用它。',
                    parameters: {
                        path: {
                            type: 'string',
                            description: '本地文件绝对路径（20MB 以内）'
                        }
                    },
                    output: {
                        schema: {
                            type: 'object',
                            additionalProperties: false,
                            properties: {
                                ok: {
                                    type: 'boolean',
                                    required: true
                                },
                                text: {
                                    type: 'string',
                                    required: true
                                }
                            }
                        },
                        render: (_args, value)=>[
                                {
                                    type: 'text',
                                    text: value.text
                                }
                            ]
                    },
                    async execute (args) {
                        const file = String(args.path ?? '').trim();
                        if (file === '') return {
                            ok: false,
                            text: 'path 不能为空'
                        };
                        const result = await sender.send_media(target, file, last_msg.get(session_key));
                        if (result.ok) return {
                            ok: true,
                            text: `已发送：${file}（${result.mode}）`
                        };
                        return {
                            ok: false,
                            text: `发送失败：${result.error ?? '未知错误'}`
                        };
                    }
                });
                const current = agent.ctx.tools.get('send_file', agent);
                if (current === undefined) {
                    agent.ctx.tools.register(media_tool);
                } else {
                    current.description = media_tool.description;
                    current.parameters = media_tool.parameters;
                    current.execute = media_tool.execute;
                }
            }
            bind_stream(agent, String(session_id));
            pending.set(String(session_id), {
                text: pending.get(String(session_id))?.text ?? '',
                ...msg_id === undefined ? {} : {
                    msgId: msg_id
                },
                target
            });
            const taskOriginId = host.tasks?.note_input(agent, {
                channel: 'qq',
                messageId: msg_id ?? `${Date.now()}-${openid}`,
                owner: shared !== '' ? 'shared-household' : `qq:${group ?? ''}:${openid}`,
                target,
                userId: openid,
                originalText: content
            });
            const message = createUserMessage({
                content: [
                    {
                        type: 'text',
                        text: content
                    }
                ],
                source: {
                    kind: 'plugin',
                    plugin: 'webhook-qq',
                    form: 'notice',
                    summary: 'QQ 消息',
                    ...taskOriginId ? {
                        taskOriginId
                    } : {}
                }
            });
            if (host.tasks || agent.status === 'idle') agent.followup(message);
            else agent.steer(message);
        } catch (error) {
            probe('inbound', 'qq.handle_failed', {
                session_id: String(session_id),
                error: String(error).slice(0, 160)
            });
            console.error(`[webhook-qq] 处理消息失败：${String(error).slice(0, 200)}`);
            await sender.send_text(target, '我这边刚才没处理成，稍后再试一次好吗？', msg_id);
        }
    };
    const get_outbox = ()=>{
        if (!outbox) outbox = new QqOutboxClient(connector_url);
        return outbox;
    };
    ctx.effect(()=>host.tasks?.register_channel('qq', {
            delivery_status: async (receipt)=>get_outbox().delivery_status(receipt),
            resolve: async (origin)=>{
                const current = origin.target.groupOpenid ? origin.sessionId : shared_session_id() || origin.sessionId;
                const agent = await wait_for_agent(brandString(current));
                bind_stream(agent, current);
                return agent;
            },
            send: async (task, text)=>{
                const id = await get_outbox().enqueue_reply({
                    text,
                    target: task.origin.target,
                    dedupeKey: `task-${task.id}`
                });
                return id;
            }
        }));
    const gateway = new QqGateway({
        baseUrl: connector_url,
        on_event: (event)=>handle_event(event.t, event.d),
        on_health: (state)=>probe('lifecycle', 'qq.subscription.health', {
                ...state,
                pid: process.pid
            }),
        log: (message)=>{
            console.error(`[webhook-qq] ${message}`);
            probe('lifecycle', 'qq.subscription.log', {
                message: message.slice(0, 160)
            });
        }
    });
    ctx.effect(()=>{
        gateway.start();
        return ()=>gateway.stop();
    });
}
