/**
 * 功能：向主人格登记 Codex 编码工具。
 * 实现：只保留参数校验和结果呈现，运行、会话与权限由 coding 插件统一处理。
 * 注册参数：Cordis tools 服务；插件服务地址与凭据来自 ServiceCatalog。
 */
                                                  
import { defineTool } from '@deepseek-ai/dsh-tools'
import { CodingPluginClient } from '../../../../../../kernel/transport/CodingPluginClient.js'

export const name = 'tool-codex'
export const inject = ['tools']
const ACTIONS = ['list_sessions', 'run', 'resume']         

/** ctx 为 Cordis 工具登记上下文；将调用交给编码插件。 */
export function apply(ctx         )       {
  ctx.tools.register(defineTool({
    name: 'codex',
    description: '让 Codex 在已登记的工作区执行完整编码任务。run 开新会话；resume 需要 session 会话 ID；list_sessions 列出现有会话。任务耗时较长，只提交一次。',
    parameters: {
      action: { type: 'string', required: true, description: 'run | resume | list_sessions' },
      workspace: { type: 'string', description: '已登记的服务端工作区别名或对应绝对路径' },
      session: { type: 'string', description: 'resume 的完整会话 ID 或 last' },
      prompt: { type: 'string', description: '自包含的完整编码任务' },
    },
    output: {
      schema: { type: 'object', additionalProperties: false, properties: {
        ok: { type: 'boolean', required: true }, text: { type: 'string', required: true },
      } },
      render: (_args, value) => [{ type: 'text', text: String(value.text ?? '') }],
    },
    /** args 为模型工具参数；exec 包含任务身份与取消信号。 */
    async execute(args, exec)                                         {
      const action = typeof args.action === 'string' ? args.action.trim() : ''
      if (!ACTIONS.includes(action                          ))
        return { ok: false, text: `未知动作 ${action}` }
      const raw = typeof args.prompt === 'string' ? args.prompt : ''
      const prompt = raw && String(exec.agent?.id ?? '').startsWith('task-')
        ? `[SynLoveTask:${exec.agent.id}]\n${raw}` : raw
      if (action !== 'list_sessions' && !prompt.trim()) return { ok: false, text: '需要非空任务描述' }
      if (action === 'resume' && !args.session) return { ok: false, text: '续会话需要 session ID' }
      try {
        const request = {
          action,
          ...typeof args.workspace === 'string' ? { workspace: args.workspace } : {},
          ...action === 'list_sessions' ? {} : { prompt },
          ...typeof args.session === 'string' ? { sessionId: args.session } : {},
        }
        const client = new CodingPluginClient()
        const value = action === 'list_sessions'
          ? await client.call('codex', request, exec.signal)
          : await client.run_job('codex', request, exec.signal)
        return { ok: value.ok, text: value.text }
      } catch (error) {
        return { ok: false, text: `Codex 插件调用失败：${String(error)}` }
      }
    },
  }))
}
