/** 功能：微信 OpenCode 指令经 coding 插件运行并保留模型授权链；注册参数见同名源码。 */
import { CodingPluginClient } from '../../../../../../../kernel/transport/CodingPluginClient.js';
import { probe } from '../diagnostics/probe.js';
const DEFAULT_MODEL_CHAIN = [
    'opencode-go/deepseek-v4.1-flash',
    'dahuangfen/gpt-5.6-sol',
    'volcengine/deepseek-v4-flash-ga-260731'
];
const CONNECTIVITY_FAILURE = /Cannot connect|ProviderHeaderTimeoutError|AI_APICallError|not supported by any configured account|ECONNREFUSED|ETIMEDOUT|ENOTFOUND|fetch failed|connect timeout|socket hang up|socket connection unexpectedly closed|stream error|ProviderError/i;
const APPROVAL_TTL_MS = Number(process.env.DSH_OPENCODE_APPROVAL_TTL_MS ?? 1_800_000);
export function parse_opencode_command(text) {
    const trimmed = text.trim();
    const lower = trimmed.toLowerCase();
    let rest;
    if (lower.startsWith('/opencode')) rest = trimmed.slice(9).trim();
    else if (lower.startsWith('/oc ')) rest = trimmed.slice(3).trim();
    else if (lower === '/oc') rest = '';
    if (rest === undefined) return undefined;
    if (!rest) return {
        action: 'help',
        text: ''
    };
    const [head, ...tail] = rest.split(/\s+/);
    const key = (head ?? '').toLowerCase();
    const body = tail.join(' ').trim();
    if (key === 'stop' || key === '停止') return {
        action: 'stop',
        text: body
    };
    if (key === 'status' || key === '状态') return {
        action: 'status',
        text: body
    };
    if (key === 'new' || key === '新开') return {
        action: 'new',
        text: body
    };
    if (key === 'help' || key === '帮助') return {
        action: 'help',
        text: body
    };
    if (key === 'yes' || key === '同意' || key === 'ok') return {
        action: 'yes',
        text: body
    };
    if (key === 'no' || key === '不同意' || key === '不用' || key === '取消') return {
        action: 'no',
        text: body
    };
    return {
        action: 'run',
        text: rest
    };
}
export class OpencodeBridge {
    store;
    push;
    coding_client;
    tasks = new Map();
    pending = new Map();
    approvals = new Map();
    chain;
    workspace;
    constructor(store, push, server_url, workspace, client){
        this.store = store;
        this.push = push;
        void server_url;
        this.workspace = workspace ?? process.env.DSH_OPENCODE_WORKSPACE?.trim() ?? process.cwd();
        const configured = process.env.DSH_OPENCODE_MODEL_CHAIN;
        this.chain = configured?.trim() ? configured.split(',').map((item)=>item.trim()).filter(Boolean) : DEFAULT_MODEL_CHAIN;
        this.coding_client = client;
    }
    coding() {
        return this.coding_client ??= new CodingPluginClient();
    }
    has_volcengine_approval(user_id) {
        const at = this.approvals.get(user_id);
        if (at === undefined) return false;
        if (Date.now() - at > APPROVAL_TTL_MS) {
            this.approvals.delete(user_id);
            return false;
        }
        return true;
    }
    async handle(user_id, session_id, command, context_token) {
        if (command.action === 'help') {
            await this.push(user_id, session_id, [
                'OpenCode：/opencode <任务>；/opencode status；/opencode stop。',
                '前两个模型连接失败后，/opencode yes|no 决定是否切到火山。',
                `工作区：${this.workspace}`,
                `模型顺序：${this.chain.join(' → ')}`
            ].join('\n'), 'assistant', context_token);
            return;
        }
        if (command.action === 'yes' || command.action === 'no') {
            const waiting = this.pending.get(user_id);
            if (!waiting || Date.now() - waiting.asked_at > APPROVAL_TTL_MS) {
                this.pending.delete(user_id);
                await this.push(user_id, session_id, '（当前没有有效的模型切换请求）', 'error', context_token);
                return;
            }
            this.pending.delete(user_id);
            if (command.action === 'no') {
                this.approvals.delete(user_id);
                await this.push(user_id, session_id, '（好，停止切换火山模型）', 'assistant', context_token);
                return;
            }
            this.approvals.set(user_id, Date.now());
            const volcanic = this.chain[2];
            if (!volcanic) throw new Error('没有配置第三模型');
            await this.push(user_id, session_id, `（用火山模型 ${volcanic} 继续）`, 'progress', context_token);
            await this.run(user_id, session_id, waiting.text, waiting.context_token ?? context_token, volcanic);
            return;
        }
        if (command.action === 'status') {
            const id = await this.job_for(user_id);
            if (!id) await this.push(user_id, session_id, '（当前没有正在运行的 OpenCode 任务）', 'assistant', context_token);
            else {
                const value = await this.coding().call('opencode', {
                    action: 'interactive_status',
                    jobId: id
                });
                if (value.state === 'done' || value.state === 'failed' || value.state === 'cancelled') {
                    this.tasks.delete(user_id);
                    await this.store.set_meta('oc_job:' + user_id, '');
                }
                const detail = value.state === 'done' ? value.text : String(value.error ?? '');
                await this.push(user_id, session_id, `（OpenCode 任务 ${id.slice(0, 8)}：${String(value.state)}）${detail ? '\n' + detail : ''}`, 'assistant', context_token);
            }
            return;
        }
        if (command.action === 'stop') {
            const stopped = await this.stop(user_id);
            await this.push(user_id, session_id, stopped ? '（已终止当前的 OpenCode 任务）' : '（当前没有正在运行的 OpenCode 任务）', 'assistant', context_token);
            return;
        }
        if (await this.job_for(user_id)) {
            await this.push(user_id, session_id, '（已有 OpenCode 任务，先等待结束或发 /opencode stop）', 'error', context_token);
            return;
        }
        if (!command.text.trim()) {
            await this.push(user_id, session_id, '（/opencode 后面要跟具体任务）', 'error', context_token);
            return;
        }
        const task = command.text.trim();
        if (this.has_volcengine_approval(user_id) && this.chain[2]) {
            await this.run(user_id, session_id, task, context_token, this.chain[2]);
            return;
        }
        const outcome = await this.try_chain(user_id, session_id, task, context_token, this.chain.slice(0, 2));
        if (outcome === 'connectivity_failed') {
            const volcanic = this.chain[2];
            if (!volcanic) {
                await this.push(user_id, session_id, '（前两个模型无法连接，且没有配置第三模型）', 'error', context_token);
                return;
            }
            this.pending.set(user_id, {
                text: task,
                context_token,
                asked_at: Date.now()
            });
            await this.push(user_id, session_id, [
                '前两个模型均因连接问题失败。',
                `只剩火山模型：${volcanic}。`,
                '回复 /opencode yes 同意，或 /opencode no 取消；我不会自行切换。'
            ].join('\n'), 'assistant', context_token);
        }
    }
    async try_chain(user_id, session_id, task, context_token, models) {
        for (const model of models){
            const result = await this.run(user_id, session_id, task, context_token, model);
            if (result.ok) return 'ok';
            if (!result.connectivity) return 'failed';
            probe('opencode-bridge', 'chain.fallback', {
                user_id,
                failed_model: model
            });
        }
        return 'connectivity_failed';
    }
    async stop(user_id) {
        const id = await this.job_for(user_id);
        if (!id) return false;
        const value = await this.coding().call('opencode', {
            action: 'interactive_cancel',
            jobId: id
        });
        if (value.state !== 'cancelled') return false;
        this.tasks.delete(user_id);
        await this.store.set_meta('oc_job:' + user_id, '');
        return true;
    }
    async job_for(user_id) {
        const cached = this.tasks.get(user_id);
        if (cached) return cached;
        const value = await this.store.get_meta('oc_job:' + user_id);
        return typeof value === 'string' && value ? value : undefined;
    }
    async run(user_id, session_id, task, context_token, model) {
        const id = crypto.randomUUID().replace(/-/g, '');
        const start = Date.now();
        this.tasks.set(user_id, id);
        await this.store.set_meta('oc_job:' + user_id, id);
        await this.store.set_meta('oc_bridge_window', JSON.stringify({
            start,
            end: 0
        }));
        await this.push(user_id, session_id, `（好呀，我让 OpenCode 开始做了～${model ? '模型 ' + model : ''}）`, 'progress', context_token);
        try {
            const started = await this.coding().call('opencode', {
                action: 'interactive_start',
                jobId: id,
                workspace: this.workspace,
                prompt: task,
                ...model ? {
                    model
                } : {},
                timeoutSec: Math.max(30, Math.min(3600, Math.round(Number(process.env.DSH_OPENCODE_TIMEOUT_MS ?? 1_800_000) / 1000)))
            });
            if (!started.ok) {
                this.tasks.delete(user_id);
                await this.store.set_meta('oc_job:' + user_id, '');
                await this.store.set_meta('oc_bridge_window', JSON.stringify({
                    start,
                    end: Date.now()
                }));
                await this.push(user_id, session_id, `（OpenCode 任务未启动：${started.text}）`, 'error', context_token);
                return {
                    ok: false,
                    connectivity: false
                };
            }
            for(;;){
                await new Promise((resolve)=>setTimeout(resolve, 1500));
                const value = await this.coding().call('opencode', {
                    action: 'interactive_status',
                    jobId: id
                });
                if (value.state === 'starting' || value.state === 'running') continue;
                await this.store.set_meta('oc_bridge_window', JSON.stringify({
                    start,
                    end: Date.now()
                }));
                this.tasks.delete(user_id);
                await this.store.set_meta('oc_job:' + user_id, '');
                if (value.state === 'cancelled') return {
                    ok: false,
                    connectivity: false
                };
                if (value.state === 'done') {
                    await this.push(user_id, session_id, value.text || '（OpenCode 任务完成，没有输出内容）', 'assistant', context_token);
                    return {
                        ok: true,
                        connectivity: false
                    };
                }
                const detail = String(value.error ?? value.text ?? '').slice(-500);
                const connectivity = CONNECTIVITY_FAILURE.test(detail);
                if (!connectivity) await this.push(user_id, session_id, `（OpenCode ${String(value.state)}${detail ? '：' + detail : ''}）`, 'error', context_token);
                return {
                    ok: false,
                    connectivity
                };
            }
        } catch (error) {
            probe('opencode-bridge', 'run.unknown', {
                user_id,
                job_id: id,
                error: String(error).slice(0, 160)
            });
            await this.push(user_id, session_id, `（OpenCode 状态暂时无法确认，保留任务 ${id.slice(0, 8)}；可发 /opencode status 查询）`, 'error', context_token);
            return {
                ok: false,
                connectivity: false
            };
        }
    }
}
