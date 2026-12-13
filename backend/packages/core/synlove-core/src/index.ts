/** 功能：Core通用会话与语音入口的装配声明，不注册新的业务服务或平台连接。
 * 注册参数：config.root为主工程根；公共模型及服务地址由ServiceCatalog注入。
 */
import type { Context } from '@deepseek-ai/cordis'
import { CoreConversationRuntime } from './CoreConversationRuntime.ts'

export const name = 'synlove-core-conversation'
export const inject = ['agents', 'agentPresets', 'sessionPersistence', 'llm']

/** ctx/config为Core依赖和根目录；只由Core生命周期持有一个通用运行时。 */
export function apply(ctx: Context, config: { root: string }): void {
  const runtime = new CoreConversationRuntime(ctx, config.root)
  ctx.effect(async () => {
    try { await runtime.start_runtime() }
    catch (error) { await runtime.close_runtime(); throw error }
    return () => runtime.close_runtime()
  })
}

// 通用会话及任务的公开入口只有Core持有，平台适配器直接复用对应模块。
export * from './session/HarnessSessionHost.ts'
export * from './agentTasks/TaskRuntime.ts'
