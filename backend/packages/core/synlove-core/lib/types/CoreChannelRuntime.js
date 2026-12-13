import * as Weixin from '@deepseek-ai/dsh-webhook-weixin';
import * as Qq from '@deepseek-ai/dsh-webhook-qq';
import { service_config } from '../../../../../../kernel/registry/ServiceCatalog.js';
import { ChannelConnectorClient } from '../../../../../../kernel/transport/ChannelConnectorClient.js';
const active = 2;
export class CoreChannelRuntime {
    ctx;
    root;
    controller = new AbortController();
    adapters = new Map();
    timer;
    pending;
    closed = false;
    constructor(ctx, root){
        this.ctx = ctx;
        this.root = root;
    }
    adapter_config(name, item, base) {
        if (!item || item.baseURL !== '/v1/connectors') throw new Error('通道必须使用所属服务代理');
        const provider = process.env.DSH_DEFAULT_PROVIDER, model = process.env.DSH_DEFAULT_MODEL;
        if (!provider || !model) throw new Error('Core缺少Models默认路由元数据');
        const common = {
            workspace_path: this.root,
            provider,
            model,
            agent_preset: 'weixin-lite',
            base_url: base
        };
        if (name === 'weixin') {
            if (Object.keys(item).sort().join(',') !== 'baseURL,baseURLEnv,token,tokenEnv' || item.baseURLEnv !== 'WEIXIN_ILINK_BASE_URL' || item.tokenEnv !== 'WEIXIN_ILINK_BOT_TOKEN' || typeof item.token !== 'string' || !/^[a-f0-9]{64}$/.test(item.token)) throw new Error('微信代理元数据无效');
            return {
                kind: 'weixin',
                config: {
                    ...common,
                    token: item.token
                }
            };
        }
        if (Object.keys(item).sort().join(',') !== 'appId,baseURL,clientSecret' || typeof item.appId !== 'string' || !item.appId || item.clientSecret !== 'synlove-channel-proxy') throw new Error('QQ代理元数据无效');
        return {
            kind: 'qq',
            config: {
                ...common,
                app_id: item.appId,
                client_secret: item.clientSecret
            }
        };
    }
    async reconcile() {
        const cfg = service_config('channels');
        const base = cfg.base_url.replace(/\/v1\/?$/, '') + '/v1/connectors';
        const rpc = new ChannelConnectorClient(base, cfg.api_key);
        const snapshot = await rpc.bootstrap(this.controller.signal);
        const desired = new Map();
        for (const name of [
            'weixin',
            'qq'
        ])if (snapshot[name] !== undefined) desired.set(name, this.adapter_config(name, snapshot[name], base));
        for (const name of [
            'weixin',
            'qq'
        ]){
            if (this.closed) return;
            const config = desired.get(name);
            const signature = config ? JSON.stringify(config) : '';
            const old = this.adapters.get(name);
            if (old?.signature === signature && old.fiber.state === active) continue;
            if (old) {
                await old.fiber.dispose();
                this.adapters.delete(name);
            }
            if (!config || this.closed) continue;
            const fiber = config.kind === 'weixin' ? this.ctx.plugin(Weixin, config.config) : this.ctx.plugin(Qq, config.config);
            try {
                await fiber;
                if (this.closed) {
                    await fiber.dispose();
                    return;
                }
                this.adapters.set(name, {
                    signature,
                    fiber
                });
                console.info(`[CoreChannels] ${name} adapter=ready`);
            } catch (error) {
                await fiber.dispose();
                console.error(`[CoreChannels] ${name} adapter=failed errorType=${error instanceof Error ? error.name : 'Error'}`);
            }
        }
    }
    start_runtime() {
        if (this.pending || this.timer || this.closed) return;
        const tick = ()=>{
            this.timer = undefined;
            this.pending = this.reconcile().catch((error)=>{
                if (!this.closed) console.error(`[CoreChannels] adapter=waiting errorType=${error instanceof Error ? error.name : 'Error'}`);
            }).finally(()=>{
                this.pending = undefined;
                if (!this.closed) this.timer = setTimeout(tick, 5000);
            });
        };
        tick();
    }
    async close_runtime() {
        this.closed = true;
        if (this.timer) clearTimeout(this.timer);
        this.controller.abort();
        await this.pending;
        const current = [
            ...this.adapters.values()
        ];
        this.adapters.clear();
        const results = await Promise.allSettled(current.map((item)=>item.fiber.dispose()));
        if (results.some((item)=>item.status === 'rejected')) console.error('[CoreChannels] adapter=cleanup_failed');
    }
}
