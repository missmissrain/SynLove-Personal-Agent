// 功能：公共内核运行产物；由同名TypeScript源码生成。
import { ServiceRpcClient } from './ServiceRpcClient.js';
import { service_config } from '../registry/ServiceCatalog.js';
export class CodingPluginClient {
    rpc;
    constructor(rpc){
        this.rpc = rpc ?? new ServiceRpcClient(service_config('plugins', {
            timeout_ms: 1_800_000
        }), 'plugins');
    }
    async call(engine, args, signal) {
        const deadline = AbortSignal.timeout(1_800_000);
        const combined = signal === undefined ? deadline : AbortSignal.any([
            signal,
            deadline
        ]);
        const result = await this.rpc.call(`server_${engine}`, args, combined);
        if (typeof result.ok !== 'boolean' || typeof result.text !== 'string') throw new Error(`${engine} 编码插件回执无效`);
        return result;
    }
    async run_job(engine, args, signal) {
        if (signal?.aborted) return {
            ok: false,
            text: '编码任务在提交前已取消'
        };
        const jobId = crypto.randomUUID().replaceAll('-', '');
        let started;
        try {
            started = await this.call(engine, {
                ...args,
                action: 'interactive_start',
                jobId,
                operation: args.action === 'resume' ? 'resume' : 'run'
            });
        } catch (error) {
            return {
                ok: false,
                text: `启动回执未知，原作业 ${jobId}，未重新提交：${String(error)}`
            };
        }
        if (!started.ok) return {
            ok: false,
            text: started.text
        };
        for(;;){
            if (signal?.aborted) {
                try {
                    const cancelled = await this.call(engine, {
                        action: 'interactive_cancel',
                        jobId
                    });
                    return {
                        ok: false,
                        text: `任务已请求取消：${String(cancelled.state)}`
                    };
                } catch (error) {
                    return {
                        ok: false,
                        text: `取消结果未知，原作业 ${jobId}：${String(error)}`
                    };
                }
            }
            let status;
            try {
                status = await this.call(engine, {
                    action: 'interactive_status',
                    jobId
                });
            } catch (error) {
                return {
                    ok: false,
                    text: `作业 ${jobId} 状态未知，未重新提交：${String(error)}`
                };
            }
            if (status.state === 'done') return {
                ok: true,
                text: status.text
            };
            if ([
                'failed',
                'cancelled',
                'unknown',
                'rejected'
            ].includes(String(status.state))) return {
                ok: false,
                text: `${String(status.error ?? status.text ?? status.state)}（作业 ${jobId}）`
            };
            await new Promise((resolve)=>setTimeout(resolve, 1_000));
        }
    }
}
