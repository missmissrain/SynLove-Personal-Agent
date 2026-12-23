import { createServer } from 'node:http';
import { randomUUID } from 'node:crypto';
import { createUserMessage } from '@deepseek-ai/dsh-llm';
export class VoiceTurnBridge {
    resolve;
    prompt;
    server;
    busy = false;
    constructor(resolve, prompt){
        this.resolve = resolve;
        this.prompt = prompt;
    }
    async start_bridge() {
        const turn_timeout_ms = Number(process.env.SYNLOVE_VOICE_REPLY_TIMEOUT_MS || 600000);
        this.server = createServer(async (req, res)=>{
            const send = (status, value)=>{
                res.writeHead(status, {
                    'Content-Type': 'application/json; charset=utf-8',
                    'Cache-Control': 'no-store'
                });
                res.end(JSON.stringify(value));
            };
            if (req.headers.origin || req.headers['sec-fetch-site'] === 'cross-site') return send(403, {
                ok: false
            });
            if (req.method === 'GET' && req.url === '/healthz') return send(200, {
                ok: true,
                service: 'core-conversation',
                protocol: 1
            });
            if (req.method === 'GET' && req.url === '/health') {
                try {
                    const agent = await this.resolve();
                    const settings = agent.ctx.get('settings');
                    const routes = agent.ctx.llm.listProviders().map((item)=>item.id);
                    return send(200, {
                        ok: routes.length > 0,
                        busy: this.busy,
                        providers: routes,
                        configuredProviders: Object.keys(settings?.get('llm-pi-ai')?.providers ?? {}),
                        settingsDocument: settings?.documentPath ?? null
                    });
                } catch  {
                    return send(503, {
                        ok: false,
                        error: '主人格未就绪'
                    });
                }
            }
            if (req.method !== 'POST' || req.url !== '/v1/voice/reply') return send(404, {
                ok: false
            });
            if (this.busy) return send(409, {
                ok: false,
                error: '主人格正在处理语音'
            });
            this.busy = true;
            let stage = 'readRequest';
            try {
                const chunks = [];
                let size = 0;
                for await (const part of req){
                    size += part.length;
                    if (size > 32768) throw Error('语音正文过长');
                    chunks.push(part);
                }
                const body = JSON.parse(Buffer.concat(chunks).toString('utf8'));
                if (typeof body.text !== 'string' || !body.text.trim() || body.text.length > 8000) throw Error('语音正文无效');
                stage = 'resolveAgent';
                const agent = await this.resolve();
                if (agent.status !== 'idle') return send(409, {
                    ok: false,
                    error: '主人格正在处理其他任务'
                });
                const directReminder = await this.try_voice_reminder(body.text.trim());
                if (directReminder) return send(200, {
                    ok: true,
                    reply: JSON.stringify({
                        text: directReminder,
                        ttsEmotion: 'gentle'
                    })
                });
                stage = 'prepareTurn';
                const is_text = body.mode === 'text';
                const flag = Symbol.for('synlove.voice.turn');
                const key = randomUUID();
                const channel = String(body.channel ?? '').trim();
                const userId = String(body.userId ?? body.user_id ?? '').trim();
                let channelOrigin = null;
                if (channel) {
                    const originId = channel + ':' + key;
                    const taskRuntime = agent.tasks ?? agent.ctx?.tasks;
                    taskRuntime?.store?.save_origin?.(originId, String(agent.id), {
                        channel,
                        messageId: key,
                        userId: userId || 'test:' + channel,
                        owner: 'shared-household',
                        originalText: body.text.trim()
                    });
                    channelOrigin = {
                        kind: 'plugin',
                        plugin: channel === 'qq' ? 'webhook-qq' : channel === 'test' ? 'test' : 'dsh-webhook-weixin',
                        form: 'notice',
                        summary: '测试通道',
                        taskOriginId: originId
                    };
                }
                ;
                agent[flag] = key;
                const boundary = agent.session.snapshotEvents().length;
                const section = agent.ctx.systemPrompt.section({
                    name: 'synlove:voice-reply',
                    order: 99995,
                    text: ()=>agent[flag] === key ? is_text ? '' : this.prompt : ''
                });
                let dispose = ()=>{};
                let dispose_error = ()=>{};
                let timer;
                let ended = false;
                try {
                    const done = new Promise((resolve, reject)=>{
                        dispose = agent.ctx.on('session/event', (session, event)=>{
                            if (String(session.id) !== String(agent.id) || event.type !== 'turn/end') return;
                            resolve();
                        });
                        dispose_error = agent.ctx.on('agent/error', ({ agent: subject, error })=>{
                            if (subject === agent) reject(error instanceof Error ? error : Error('主人格执行失败'));
                        });
                        timer = setTimeout(()=>{
                            reject(Error('主人格回复超时'));
                            if (agent[flag] === key && agent.status !== 'idle') {
                                agent.cancel({
                                    kind: 'timeout'
                                }, {
                                    keepInbox: true
                                });
                            }
                        }, turn_timeout_ms);
                        stage = 'generateReply';
                        agent.followup(createUserMessage({
                            content: [
                                {
                                    type: 'text',
                                    text: body.text.trim()
                                }
                            ],
                            source: channelOrigin || {
                                kind: 'user',
                                rpcId: key
                            }
                        }));
                    });
                    await done;
                    ended = true;
                    stage = 'collectReply';
                    const events = agent.session.snapshotEvents().slice(boundary);
                    const end = events.filter((e)=>e.type === 'turn/end').at(-1);
                    const reason = end?.data?.reason;
                    if ((typeof reason === 'string' ? reason : reason?.kind) !== 'completed') throw Error('主人格本轮未正常完成');
                    const last = events.filter((e)=>e.type === 'assistant/message' && e.data.turn === end.data.turn).at(-1);
                    const text = last?.data.message?.content?.filter((p)=>p.type === 'text').map((p)=>p.text).join('\n').trim();
                    if (!text) throw Error('主人格没有返回正文');
                    send(200, {
                        ok: true,
                        reply: text
                    });
                } finally{
                    if (timer) clearTimeout(timer);
                    dispose();
                    dispose_error();
                    if (typeof section === 'function') section();
                    if (ended || agent.status === 'idle') setTimeout(()=>{
                        if (agent[flag] === key) delete agent[flag];
                    }, 0);
                    else {
                        const clean = agent.ctx.on('session/event', (session, event)=>{
                            if (String(session.id) === String(agent.id) && event.type === 'turn/end') {
                                setTimeout(()=>{
                                    if (agent[flag] === key) delete agent[flag];
                                    clean();
                                }, 0);
                            }
                        });
                    }
                }
            } catch (error) {
                const kind = error instanceof Error ? error.name : 'UnknownError';
                const detail = error instanceof Error ? error.message.replace(/sk-[a-zA-Z0-9_-]+|Bearer\s+\S+/g, '[redacted]').slice(0, 160) : '';
                console.error(`[VoiceTurnBridge] ${stage} ${kind}: ${detail}`);
                send(502, {
                    ok: false,
                    error: '主人格语音回合失败',
                    errorStage: stage,
                    errorType: kind
                });
            } finally{
                this.busy = false;
            }
        });
        this.server.requestTimeout = turn_timeout_ms + 20000;
        await new Promise((resolve, reject)=>{
            this.server.once('error', reject);
            const port = Number(process.env.SYNLOVE_PRIMARY_AGENT_PORT ?? '');
            if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('主人格服务端口未由ServiceCatalog注入');
            this.server.listen(port, '127.0.0.1', resolve);
        });
    }
    stop_bridge() {
        this.server?.close();
    }
    /** 识别明确的相对时间提醒并通过插件 MCP 创建，返回真实回执正文。 */
    async try_voice_reminder(text) {
        if (!/(提醒|闹钟|叫我|reminder|alarm)/i.test(text)) return null;
        const match = text.match(/(\d+)\s*(秒|分钟|分|小时|时)后/) || text.match(/(\d+)\s*seconds?/i) || text.match(/(\d+)\s*minutes?/i);
        if (!match) return null;
        const amount = Number(match[1]);
        const unit = match[2] || (match[0].toLowerCase().includes('minute') ? '分钟' : '秒');
        const factor = unit === '小时' || unit === '时' ? 3600 : unit === '分钟' || unit === '分' ? 60 : 1;
        if (!Number.isFinite(amount) || amount < 1 || amount * factor > 31536000) return null;
        const contentMatch = text.match(/内容是\s*(.+)$/) || text.match(/提醒我\s*(.+)$/) || text.match(/content\s*(?:is|:)\s*(.+)$/i);
        const content = String(contentMatch?.[1] || text.replace(match[0], '').replace(/请?设置(一个)?|提醒我?/g, '').trim()).trim();
        if (!content) return null;
        const result = await fetch(process.env.SYNLOVE_PLUGIN_MCP_URL || 'http://127.0.0.1:8830/mcp', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                jsonrpc: '2.0',
                id: randomUUID(),
                method: 'tools/call',
                params: {
                    name: 'remind_add',
                    arguments: {
                        text: content,
                        inSeconds: amount * factor
                    }
                }
            })
        });
        if (!result.ok) throw Error(`提醒 MCP HTTP ${result.status}`);
        const value = await result.json();
        if (value.error) throw Error(`提醒 MCP ${value.error.message || value.error.code}`);
        if (value.result?.isError) throw Error(value.result.content?.[0]?.text || '提醒 MCP 返回失败');
        return value.result?.content?.[0]?.text || '提醒已创建';
    }
}
