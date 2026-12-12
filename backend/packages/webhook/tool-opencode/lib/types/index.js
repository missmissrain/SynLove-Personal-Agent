/**
 * 功能：向主人格登记 OpenCode 编码工具并阻止错误的 shell 续会话调用。
 * 实现：模型只提供已登记工作区及会话；实际执行、attach、fork 和回执归 coding 插件。
 * 注册参数：Cordis tools 服务；插件服务地址与凭据由 ServiceCatalog 注入。
 */
                                                  
import { defineTool } from '@deepseek-ai/dsh-tools'
                                                                            
import { CodingPluginClient } from '../../../../../../kernel/transport/CodingPluginClient.js'

export const name = 'tool-opencode'
export const inject = ['tools']
const ACTIONS = ['list_sessions', 'run', 'export', 'stats']         

/** ctx 为 Cordis 工具上下文；拦截缺 fork 的 shell 调用并登记插件工具。 */
export function apply(ctx         )       {
  ctx.on('tools/pre-execute', (exec               , next                                )                           => {
    /** exec 为即将运行的工具请求；next 为后续检查器。 */
    if (exec.name === 'pwsh' || exec.name === 'bash') {
      const args = exec.arguments                                     
      const command = typeof args?.command === 'string' ? args.command : ''
      if (/opencode/i.test(command) && /(^|\s)(-s|--session)(\s|=)/.test(command) && !/--fork/.test(command))
        return Promise.resolve({ kind: 'deny', reason: 'OpenCode 续会话请调用 opencode 工具；直接运行 CLI 必须 attach 服务并使用 --fork。' })
    }
    return next()
  })

  ctx.tools.register(defineTool({
    name: 'opencode',
    description: '让 OpenCode 在已登记的工作区执行任务，或查询、导出指定会话。运行现有会话前会核对完整 ID 并 fork；工作区与会话不能猜测。',
    parameters: {
      action: { type: 'string', required: true, description: 'run | list_sessions | export | stats' },
      workspace: { type: 'string', description: '已登记的服务端工作区别名或对应绝对路径' },
      session: { type: 'string', description: '会话完整 ID；导出时必填' },
      prompt: { type: 'string', description: '自包含的完整编码任务' },
    },
    output: {
      schema: { type: 'object', additionalProperties: false, properties: {
        ok: { type: 'boolean', required: true }, text: { type: 'string', required: true },
      } },
      render: (_args, value) => [{ type: 'text', text: String(value.text ?? '') }],
    },
    /** args 为模型参数；exec 包含任务身份及取消信号。 */
    async execute(args, exec)                                         {
      const action = typeof args.action === 'string' ? args.action.trim() : ''
      if (!ACTIONS.includes(action                          )) return { ok: false, text: `未知动作 ${action}` }
      if (action === 'run' && !args.workspace) return { ok: false, text: '需要明确工作区，请给出已登记的工作区别名或绝对路径' }
      if (action === 'export' && !args.session) return { ok: false, text: '导出会话需要完整会话 ID' }
      const raw = typeof args.prompt === 'string' ? args.prompt : ''
      const prompt = raw && String(exec.agent?.id ?? '').startsWith('task-')
        ? `[SynLoveTask:${exec.agent.id}]\n${raw}` : raw
      if (action === 'run' && !prompt.trim()) return { ok: false, text: '需要非空任务描述' }
      try {
        const request = {
          action,
          ...typeof args.workspace === 'string' ? { workspace: args.workspace } : {},
          ...action === 'run' ? { prompt } : {},
          ...typeof args.session === 'string' ? { sessionId: args.session } : {},
        }
        const client = new CodingPluginClient()
        const value = action === 'run'
          ? await client.run_job('opencode', request, exec.signal)
          : await client.call('opencode', request, exec.signal)
        return { ok: value.ok, text: value.text }
      } catch (error) {
        return { ok: false, text: `OpenCode 插件调用失败：${String(error)}` }
      }
    },
  }))
}
