/** 功能：编码会话通知仅消费 coding 插件快照并经微信通道投递。 */
import { CodingPluginClient } from '../../../../../../../kernel/transport/CodingPluginClient.js';
import { probe } from '../diagnostics/probe.js';
export class OpencodeWatcher {
    store;
    push;
    poll_ms;
    summary_limit;
    idle_ms;
    client;
    timer;
    sweeping = false;
    seeded = false;
    constructor(options){
        this.store = options.store;
        this.push = options.push;
        this.poll_ms = options.poll_ms ?? Number(process.env.DSH_OPENCODE_WATCH_MS ?? 10000);
        this.summary_limit = options.summary_limit ?? Number(process.env.DSH_OPENCODE_SUMMARY_LIMIT ?? 1800);
        this.idle_ms = options.idle_ms ?? Number(process.env.DSH_OPENCODE_IDLE_MS ?? 8000);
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
            const value = await this.client.call('opencode', {
                action: 'recent_completed',
                limit: 10,
                summaryLimit: this.summary_limit
            });
            if (!Array.isArray(value.items)) throw new Error('OpenCode 快照协议无效');
            for (const item of value.items){
                if (Date.now() - item.updated_at < this.idle_ms) continue;
                if (await this.within_bridge_window(item.created_at)) {
                    probe('opencode-watch', 'skip_bridge_session', {
                        session_id: item.id
                    });
                    continue;
                }
                const key = 'oc_done:' + item.id;
                if (await this.store.get_meta(key) === item.message_id) continue;
                await this.store.set_meta(key, item.message_id);
                if (!this.seeded || !item.text.trim()) continue;
                const task = item.task || item.title;
                if (task.startsWith('[SynLoveTask:')) continue;
                const name = item.workspace.split(/[\\/]/).filter(Boolean).pop() ?? item.workspace;
                const body = [
                    'OpenCode 任务完成',
                    `项目：${name}`,
                    `任务：${task.slice(0, 80)}`,
                    '',
                    '结果：',
                    item.text.slice(0, this.summary_limit)
                ].join('\n');
                probe('opencode-watch', 'notify', {
                    session_id: item.id
                });
                for (const user_id of (await this.store.list_users()))await this.push(user_id, body);
            }
            this.seeded = true;
        } catch (error) {
            probe('opencode-watch', 'sweep_failed', {
                error: String(error)
            });
        } finally{
            this.sweeping = false;
        }
    }
    async within_bridge_window(created_at) {
        const raw = await this.store.get_meta('oc_bridge_window');
        if (!raw) return false;
        try {
            const window = JSON.parse(raw);
            const start = window.start ?? 0;
            const end = window.end ?? 0;
            return created_at >= start - 2000 && (end === 0 || created_at <= end + 15000);
        } catch  {
            return false;
        }
    }
}
