import { defineTool } from '@deepseek-ai/dsh-tools';
import { CodingPluginClient } from '../../../../../../../kernel/transport/CodingPluginClient.js';
function ago(ms) {
    if (!Number.isFinite(ms) || ms <= 0) return '时间未知';
    const minutes = Math.round((Date.now() - ms) / 60_000);
    if (minutes < 1) return '刚刚';
    if (minutes < 60) return `${minutes} 分钟前`;
    const hours = Math.round(minutes / 60);
    return hours < 48 ? `${hours} 小时前` : `${Math.round(hours / 24)} 天前`;
}
function clip(value) {
    return value.length <= 6_000 ? value : `${value.slice(0, 6_000)}\n…（已截断）`;
}
function render_messages(session, messages) {
    const project = session.workspace.split(/[\\/]/).filter(Boolean).at(-1) ?? session.workspace;
    const lines = [
        `【${session.tool} 会话 ${session.id}】`,
        `任务：${session.title}`,
        `项目：${project}　状态：${session.status}　更新：${ago(session.updated_at)}`,
        ''
    ];
    if (messages.length === 0) lines.push('（这个会话里没有可读的对话内容）');
    for (const message of messages)lines.push(`[${message.role === 'user' ? '用户' : '助手'}] ${message.text}`, '');
    return clip(lines.join('\n').trimEnd());
}
export function register_bridge_session_tools(agent_ctx, client = new CodingPluginClient()) {
    agent_ctx.tools.register(defineTool({
        name: 'bridge_sessions',
        description: '列出 Codex 与 OpenCode 会话，或按 session_id 阅读聊天记录，确认后可用编码工具续会话。',
        parameters: {
            tool: {
                type: 'string',
                description: 'codex | opencode | both，默认 both。'
            },
            session_id: {
                type: 'string',
                description: '完整或唯一前缀会话 ID；省略时列出会话。'
            },
            limit: {
                type: 'number',
                description: '最多条数，默认列表 8、消息 12。'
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
                        text: String(value.text ?? '')
                    }
                ]
        },
        async execute (args) {
            const tool = String(args.tool ?? 'both').trim().toLowerCase();
            if (![
                'codex',
                'opencode',
                'both'
            ].includes(tool)) return {
                ok: false,
                text: 'tool 只能是 codex、opencode 或 both。'
            };
            const id = String(args.session_id ?? '').trim();
            const limit = Number.isFinite(Number(args.limit)) && Number(args.limit) > 0 ? Math.min(30, Math.floor(Number(args.limit))) : id ? 12 : 8;
            const engines = tool === 'both' ? [
                'codex',
                'opencode'
            ] : [
                tool
            ];
            try {
                if (id) {
                    for (const engine of engines){
                        const result = await client.call(engine, {
                            action: 'messages',
                            sessionId: id,
                            limit
                        });
                        if (!result.ok) throw new Error(String(result.text));
                        const hit = result.result;
                        if (hit) return {
                            ok: true,
                            text: render_messages(hit.session, hit.messages)
                        };
                    }
                    return {
                        ok: true,
                        text: `没有找到会话“${id}”。请先列出会话并核对 ID。`
                    };
                }
                const lines = [];
                for (const engine of engines){
                    const result = await client.call(engine, {
                        action: 'sessions',
                        limit
                    });
                    if (!result.ok || !Array.isArray(result.items)) throw new Error(`${engine} 会话查询失败：${result.text}`);
                    const items = result.items;
                    lines.push(`【${engine} 会话】最近 ${items.length} 个：`);
                    for (const item of items){
                        const project = item.workspace.split(/[\\/]/).filter(Boolean).at(-1) ?? item.workspace;
                        lines.push(`- ${item.id}　任务：${item.title}`, `    项目：${project}　状态：${item.status}　更新：${ago(item.updated_at)}`);
                    }
                    lines.push('');
                }
                return {
                    ok: true,
                    text: clip(lines.join('\n').trimEnd() + '\n（要读会话记录，请传 session_id。）')
                };
            } catch (error) {
                return {
                    ok: false,
                    text: `编码会话服务不可用：${String(error)}`
                };
            }
        }
    }));
}
