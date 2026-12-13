// 功能：公共内核运行产物；由同名TypeScript源码生成。
import { randomUUID } from 'node:crypto';
import { NodeHttpClient } from './NodeHttpClient.cjs';
export class ChannelConnectorClient {
    base;
    key;
    constructor(base, key = process.env.SYNLOVE_CHANNELS_API_KEY ?? ''){
        const url = new URL(base);
        if (![
            'http:',
            'https:'
        ].includes(url.protocol) || ![
            '127.0.0.1',
            'localhost',
            '[::1]'
        ].includes(url.hostname) || url.username || url.password || url.search || url.hash || !url.pathname.endsWith('/v1/connectors')) throw new Error('Channels连接器入口必须由本机服务提供');
        this.base = base.replace(/\/$/, '');
        this.key = key;
    }
    async bootstrap(signal) {
        const response = await NodeHttpClient.request(this.base + '/bootstrap', {
            headers: this.key ? {
                Authorization: `Bearer ${this.key}`
            } : {},
            signal: signal ? AbortSignal.any([
                signal,
                AbortSignal.timeout(5000)
            ]) : AbortSignal.timeout(5000)
        });
        if (!response.ok) throw new Error(`Channels启动接口 HTTP ${response.status}`);
        const reply = await response.json();
        if (reply?.service !== 'channels' || reply.protocol !== 1 || reply.connectorProtocol !== 1) throw new Error('Channels启动协议身份无效');
        return reply;
    }
    async call(action, args, signal, timeout = 120_000) {
        const id = randomUUID().replaceAll('-', '');
        const headers = {
            'Content-Type': 'application/json',
            ...this.key ? {
                Authorization: `Bearer ${this.key}`
            } : {}
        };
        const cancel = ()=>{
            void NodeHttpClient.request(this.base + '/cancel', {
                method: 'POST',
                headers,
                body: JSON.stringify({
                    id
                }),
                signal: AbortSignal.timeout(2000)
            }).then((response)=>response.body?.cancel()).catch(()=>{});
        };
        signal?.throwIfAborted();
        const deadline = AbortSignal.timeout(timeout);
        const combined = signal ? AbortSignal.any([
            signal,
            deadline
        ]) : deadline;
        combined.addEventListener('abort', cancel, {
            once: true
        });
        try {
            const response = await NodeHttpClient.request(this.base + '/call', {
                method: 'POST',
                headers,
                body: JSON.stringify({
                    id,
                    action,
                    args
                }),
                signal: combined
            });
            if (!response.ok) throw new Error(`Channels协议接口 HTTP ${response.status}`);
            const reply = await response.json();
            if (reply?.service !== 'channels' || reply.protocol !== 1 || typeof reply.ok !== 'boolean') throw new Error('Channels协议响应身份无效');
            if (!reply.ok) {
                const error = new Error('Channels协议调用失败：' + String(reply.errorType || 'Error'));
                if (typeof reply.retryable === 'boolean') error.retryable = reply.retryable;
                if (typeof reply.rateLimited === 'boolean') error.rate_limited = reply.rateLimited;
                throw error;
            }
            return reply.value;
        } finally{
            combined.removeEventListener('abort', cancel);
        }
    }
}
