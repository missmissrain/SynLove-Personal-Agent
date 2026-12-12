/** 功能：编码会话通知仅消费 coding 插件快照并经微信通道投递。 */
import { CodingPluginClient } from '../../../../../../../kernel/transport/CodingPluginClient.js';
import { probe } from '../diagnostics/probe.js';
export class CodexWatcher {
    store;
    push;
    poll_ms;
    summary_limit;
    client;
    timer;
    sweeping = false;
    seeded = false;
    constructor(options){
        this.store = options.store;
        this.push = options.push;
        this.poll_ms = options.poll_ms ?? Number(process.env.DSH_CODEX_WATCH_MS ?? 8000);
        this.summary_limit = options.summary_limit ?? Number(process.env.DSH_CODEX_SUMMARY_LIMIT ?? 1800);
        this.client = options.client;
    }
    start() {
        if (this.timer !== undefined) return;
        const timer = setInterval(()=>{
            void this.sweep();
        }, this.poll_ms);
        timer.unref?.();
        this.timer = timer;
        void this.sweep();
    }
    stop() {
        if (this.timer !== undefined) clearInterval(this.timer);
        this.timer = undefined;
    }
    async sweep_once() {
        await this.sweep();
    }
    async sweep() {
        if (this.sweeping) return;
        this.sweeping = true;
        try {
            this.client ??= new CodingPluginClient();
            const value = await this.client.call('codex', {
                action: 'recent_completed',
                limit: 8,
                summaryLimit: this.summary_limit
            });
            if (!Array.isArray(value.items)) throw new Error('Codex 快照协议无效');
            const items = value.items;
            if (items.length === 0) return;
            for (const item of items){
                if (item.title.startsWith('[SynLoveTask:')) continue;
                const key = 'codex_watch:' + item.thread_id;
                const signature = `${item.status}|${item.event_at ?? ''}`;
                if (await this.store.get_meta(key) === signature) continue;
                await this.store.set_meta(key, signature);
                if (!this.seeded || item.status !== '已完成' && item.status !== '已中止') continue;
                const name = item.workspace.split(/[\\/]/).filter(Boolean).pop() ?? item.workspace;
                const summary = item.status === '已中止' ? '（任务被中止）' : item.summary.slice(0, this.summary_limit);
                const body = [
                    `Codex 任务${item.status}`,
                    `项目：${name}`,
                    `任务：${item.title.slice(0, 80)}`,
                    '',
                    '结果：',
                    summary || '（没有取到结果文本）'
                ].join('\n');
                probe('codex-watch', 'notify', {
                    thread_id: item.thread_id,
                    status: item.status,
                    event_at: item.event_at
                });
                for (const user_id of (await this.store.list_users()))await this.push(user_id, body);
            }
            this.seeded = true;
        } catch (error) {
            probe('codex-watch', 'sweep_failed', {
                error: String(error)
            });
        } finally{
            this.sweeping = false;
        }
    }
}
