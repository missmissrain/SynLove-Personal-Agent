import { ServiceRpcClient } from '../../../../../../../kernel/transport/ServiceRpcClient.js';
import { service_config } from '../../../../../../../kernel/registry/ServiceCatalog.js';
import { probe } from '../diagnostics/Probe.js';
export class AgentReasoning {
    role;
    notice = '';
    constructor(role){
        this.role = role;
    }
    async read_level() {
        try {
            const client = new ServiceRpcClient(service_config('core', {
                timeout_ms: 5000
            }), 'core');
            const data = await client.get_json('/core/reasoning');
            if (data.ok !== true || !Array.isArray(data.controls)) throw new Error('invalid');
            const control = data.controls.find((item)=>item?.key === `reasoning.${this.role}`);
            const level = control?.value;
            if (![
                'low',
                'medium',
                'high',
                'xhigh',
                'max'
            ].includes(level)) throw new Error('invalid');
            return level;
        } catch  {
            this.report_state('unknown', undefined, 'core-unavailable');
            return undefined;
        }
    }
    attach_agent(agent) {
        agent.ctx.on('agent/request', async (payload, next)=>{
            const resolved = await next();
            const level = await this.read_level();
            const info = await agent.ctx.llm.resolveModelInfo(resolved.provider, resolved.model, payload.signal);
            const { reasoningEffort: _inherited, ...base } = resolved;
            const supported = level !== undefined && info.reasoning?.efforts?.some((item)=>item.id === level);
            if (level !== undefined) this.report_state(level, supported ? level : info.reasoning?.defaultEffort, supported ? 'applied' : 'model-default');
            return supported ? {
                ...base,
                reasoningEffort: level
            } : base;
        }, {
            prepend: true
        });
    }
    report_state(requested, effective, mode) {
        const key = `${requested}:${effective ?? ''}:${mode}`;
        if (this.notice === key) return;
        this.notice = key;
        probe('agent-task', 'reasoning.configured', {
            role: this.role,
            requested,
            effective: effective ?? 'default',
            mode
        });
    }
}
