// 功能：公共内核运行产物；由同名TypeScript源码生成。
export class ServiceRpcClient {
    base_url;
    api_key;
    timeout_ms;
    service;
    constructor(options, service){
        this.base_url = options.base_url.replace(/\/+$/, '');
        this.api_key = options.api_key;
        this.timeout_ms = Math.max(1_000, Math.min(120_000, options.timeout_ms ?? 30_000));
        this.service = service;
    }
    async call(name, args = {}) {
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
        return this.execute('/admin', {
            jsonrpc: '2.0',
            id: 1,
            method: 'service/admin',
            params: {
                ...args,
                action
            }
        });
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
        const response = await fetch(this.base_url + path, {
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
