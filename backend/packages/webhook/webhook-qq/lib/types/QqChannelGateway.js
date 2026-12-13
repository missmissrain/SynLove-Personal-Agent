import { ChannelConnectorClient } from '../../../../../../kernel/transport/ChannelConnectorClient.js';
export class QqChannelGateway {
    options;
    rpc;
    controller;
    generation = 0;
    constructor(options){
        this.options = options;
        this.rpc = new ChannelConnectorClient(options.baseUrl);
    }
    start() {
        if (this.controller && !this.controller.signal.aborted) return;
        this.controller = new AbortController();
        void this.run_loop(++this.generation, this.controller.signal);
    }
    stop() {
        this.generation++;
        this.controller?.abort();
        this.controller = undefined;
        this.options.on_health?.({
            phase: 'stopped',
            expires_at: Date.now()
        });
    }
    async run_loop(generation, signal) {
        const live = ()=>generation === this.generation && !signal.aborted;
        let started = false, failures = 0;
        while(live()){
            try {
                if (!started) {
                    await this.rpc.call('qq.start', {}, signal);
                    started = true;
                }
                const result = await this.rpc.call('qq.poll', {}, signal, 30_000);
                if (!live()) return;
                if (!Array.isArray(result?.events) || typeof result.health?.phase !== 'string') throw new Error('QQ订阅回执无效');
                this.options.on_health?.(result.health);
                for (const row of result.events){
                    if (!live()) return;
                    if (!Number.isSafeInteger(row.id) || row.id <= 0 || typeof row.event?.t !== 'string' || !row.event.d) throw new Error('QQ入站事件无效');
                    await this.options.on_event(row.event);
                    if (!live()) return;
                    await this.rpc.call('qq.ack', {
                        id: row.id
                    }, signal);
                }
                failures = 0;
            } catch (error) {
                if (!live()) return;
                started = false;
                this.options.on_health?.({
                    phase: 'reconnecting',
                    expires_at: Date.now() + 30_000
                });
                this.options.log?.('Channels订阅失败：' + (error instanceof Error ? error.name : 'Error'));
                await new Promise((resolve)=>{
                    const done = ()=>{
                        clearTimeout(timer);
                        signal.removeEventListener('abort', done);
                        resolve();
                    };
                    const timer = setTimeout(done, Math.min(5000, 250 * 2 ** Math.min(++failures, 5)));
                    signal.addEventListener('abort', done, {
                        once: true
                    });
                    if (signal.aborted) done();
                });
            }
        }
    }
}
