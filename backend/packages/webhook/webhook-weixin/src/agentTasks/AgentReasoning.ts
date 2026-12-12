/**
 * 角色思考强度：每次模型请求从 Core HTTP 读取权威设置，按实际路由能力设置参数。
 * 参数role为presenter或worker；Core 不可用时记录诊断并使用模型默认值。
 */
import { ServiceRpcClient } from '../../../../../../kernel/transport/ServiceRpcClient.ts'
import { service_config } from '../../../../../../kernel/registry/ServiceCatalog.ts'
import { probe } from '../diagnostics/probe.ts'

export class AgentReasoning {
  private notice = ''
  /** role为固定内部角色；不从用户消息或工具参数接收。 */
  constructor(private role: 'presenter' | 'worker') {}

  /** 无参数；每步从 Core 读取最新设置；失联时返回空档位并记录诊断。 */
  async read_level(): Promise<string | undefined> {
    try {
      const client = new ServiceRpcClient(service_config('core', { timeout_ms: 5000 }), 'core')
      const data = await client.get_json('/core/reasoning')
      if (data.ok !== true || !Array.isArray(data.controls)) throw new Error('invalid')
      const control = data.controls.find((item: any) => item?.key === `reasoning.${this.role}`)
      const level = control?.value
      if (!['low', 'medium', 'high', 'xhigh', 'max'].includes(level)) throw new Error('invalid')
      return level
    } catch {
      this.report_state('unknown', undefined, 'core-unavailable')
      return undefined
    }
  }

  /** agent为真实会话；最外层请求中间件在模型路由确定后处理强度，不改在途请求。 */
  attach_agent(agent: any): void {
    agent.ctx.on('agent/request', async (payload: any, next: any) => {
      const resolved = await next()
      const level = await this.read_level()
      const info = await agent.ctx.llm.resolveModelInfo(resolved.provider, resolved.model, payload.signal)
      const { reasoningEffort: _inherited, ...base } = resolved
      const supported = level !== undefined && info.reasoning?.efforts?.some((item: any) => item.id === level)
      if (level !== undefined) this.report_state(level, supported ? level : info.reasoning?.defaultEffort,
        supported ? 'applied' : 'model-default')
      return supported ? { ...base, reasoningEffort: level } : base
    }, { prepend: true })
  }

  /** requested/effective为档位，mode为兼容状态；变化时记录一次，不含消息和凭据。 */
  private report_state(requested: string, effective: string | undefined, mode: string): void {
    const key = `${requested}:${effective ?? ''}:${mode}`
    if (this.notice === key) return
    this.notice = key
    probe('agent-task', 'reasoning.configured', { role: this.role, requested, effective: effective ?? 'default', mode })
  }
}
