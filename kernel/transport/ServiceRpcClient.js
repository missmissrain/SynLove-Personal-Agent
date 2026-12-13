// 功能：公共内核运行产物；由同名TypeScript源码生成。
import { NodeHttpClient } from './NodeHttpClient.cjs';
export class ServiceRpcClient {
    base_url;
    api_key;
    timeout_ms;
    service;
    fetch_impl;
    constructor(options, service){
        this.base_url = options.base_url.replace(/\/+$/, '');
        this.api_key = options.api_key;
        this.timeout_ms = Math.max(1_000, Math.min(service === 'plugins' ? 1_800_000 : service === 'modelhub' ? 300_000 : 120_000, options.timeout_ms ?? 30_000));
        this.service = service;
        this.fetch_impl = options.fetch_impl ?? NodeHttpClient.request;
    }
    async get_json(path, signal) {
        return await this.request(path, signal ? AbortSignal.any([
            signal,
            AbortSignal.timeout(this.timeout_ms)
        ]) : AbortSignal.timeout(this.timeout_ms));
    }
    async post_json(path, body, signal) {
        return await this.request(path, signal ? AbortSignal.any([
            signal,
            AbortSignal.timeout(this.timeout_ms)
        ]) : AbortSignal.timeout(this.timeout_ms), body);
    }
    async call(name, args = {}, signal) {
        if (this.service === 'plugins') {
            const reply = await this.request('/mcp', signal ?? AbortSignal.timeout(this.timeout_ms), {
                jsonrpc: '2.0',
                id: 1,
                method: 'tools/call',
                params: {
                    name,
                    arguments: args
                }
            });
            if (reply.error) throw new Error(`插件 MCP ${name} 失败`);
            const result = reply.result;
            if (result?.isError === true) {
                const content = result.content;
                throw new Error(content?.map((item)=>item.text ?? '').join('\n') || `插件 ${name} 执行失败`);
            }
            if (result?.structuredContent === null || typeof result?.structuredContent !== 'object' || Array.isArray(result.structuredContent)) throw new Error(`插件 ${name} 响应协议无效`);
            return result.structuredContent;
        }
        return this.execute('/rpc', {
            jsonrpc: '2.0',
            id: 1,
            method: 'tools/call',
            params: {
                name,
                arguments: args
            }
        });
    }
    async admin(action, args = {}) {
        if (this.service !== 'plugins') throw new Error('管理动作只由插件服务提供');
        const reply = await this.request('/v1/memory/admin', AbortSignal.timeout(this.timeout_ms), {
            ...args,
            action,
            requestId: `memory-${crypto.randomUUID()}`
        });
        if (reply.ok !== true || reply.value === null || typeof reply.value !== 'object' || Array.isArray(reply.value)) throw new Error('记忆管理响应协议无效');
        return reply.value;
    }
    async execute(path, message) {
        const controller = new AbortController();
        const timer = setTimeout(()=>controller.abort(), this.timeout_ms);
        const key = `${this.service}-${crypto.randomUUID()}`;
        try {
            let operation = await this.request(path, controller.signal, {
                requestId: key,
                message
            });
            while(operation.state === 'running'){
                if (operation.id !== key) throw new Error(`${this.service} 服务操作ID不匹配`);
                await new Promise((resolve)=>setTimeout(resolve, 100));
                operation = await this.request(`/operations/${encodeURIComponent(key)}`, controller.signal);
            }
            if (operation.state !== 'done') throw new Error(`${this.service} 服务任务状态 ${String(operation.state)}`);
            const outer = operation.result;
            if (outer?.error) throw new Error(`${this.service} 服务RPC失败`);
            const result = outer?.result ?? outer;
            if (result?.isError === true) {
                const content = result.content;
                throw new Error(content?.map((item)=>item.text ?? '').join('\n') || `${this.service} 服务业务调用失败`);
            }
            const value = result?.structuredContent;
            if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new Error(`${this.service} 服务响应协议无效`);
            return value;
        } finally{
            clearTimeout(timer);
        }
    }
    async request(path, signal, body) {
        const response = await this.fetch_impl(this.base_url + path, {
            method: body === undefined ? 'GET' : 'POST',
            signal,
            redirect: 'error',
            headers: {
                'Content-Type': 'application/json',
                ...this.api_key === '' ? {} : {
                    Authorization: `Bearer ${this.api_key}`
                }
            },
            ...body === undefined ? {} : {
                body: JSON.stringify(body)
            }
        });
        if (!response.ok) throw new Error(`${this.service} 服务${body === undefined ? '轮询 ' : ''}HTTP ${response.status}`);
        return await response.json();
    }
}
