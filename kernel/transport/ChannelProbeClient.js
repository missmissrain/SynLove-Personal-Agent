// 功能：公共内核运行产物；由同名TypeScript源码生成。
import { service_config } from '../registry/ServiceCatalog.js';
import { NodeHttpClient } from './NodeHttpClient.cjs';
export class ChannelProbeClient {
    static items = [];
    static timer;
    static busy = false;
    static dropped = 0;
    static enqueue_event(row) {
        if (!process.env.SYNLOVE_CHANNELS_BASE_URL) return;
        if (Buffer.byteLength(JSON.stringify(row), 'utf8') > 8192 || this.items.length >= 256) {
            this.dropped++;
            this.schedule_flush();
            return;
        }
        this.items.push(row);
        this.schedule_flush();
    }
    static schedule_flush() {
        if (this.timer || this.busy) return;
        this.timer = setTimeout(()=>{
            this.timer = undefined;
            void this.flush_events();
        }, 100);
        this.timer.unref?.();
    }
    static async flush_events() {
        if (this.busy) return;
        this.busy = true;
        const events = this.items.splice(0, 16);
        try {
            if (events.length) {
                const config = service_config('channels');
                const base = config.base_url.replace(/\/v1\/?$/, '');
                const response = await NodeHttpClient.request(base + '/v1/probes/events', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        ...config.api_key ? {
                            Authorization: `Bearer ${config.api_key}`
                        } : {}
                    },
                    body: JSON.stringify({
                        events
                    }),
                    signal: AbortSignal.timeout(1500)
                });
                if (!response.ok) throw new Error('ChannelProbeRejected');
                const reply = await response.json();
                if (reply?.ok !== true || reply.service !== 'channels' || reply.protocol !== 1 || reply.accepted !== events.length) throw new Error('ChannelProbeInvalidReply');
            }
        } catch  {
            this.dropped += events.length;
        } finally{
            this.busy = false;
            if (this.dropped) {
                console.error(`[CoreChannelProbe] unavailable dropped=${this.dropped}`);
                this.dropped = 0;
            }
            if (this.items.length) this.schedule_flush();
        }
    }
}
