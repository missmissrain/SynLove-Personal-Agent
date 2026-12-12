/**
 * 功能：通过插件服务公共 MCP 调用编码能力。
 * 实现：工作区、会话与模型参数原样交给唯一编码插件；长任务限制等待时间并传播取消。
 * 注册参数：rpc 为可注入传输替身；默认读取 ServiceCatalog 的 plugins 地址与凭据。
 */
import { ServiceRpcClient } from './ServiceRpcClient.ts'
import { service_config } from '../registry/ServiceCatalog.ts'

/** 编码插件的统一调用客户端。 */
export class CodingPluginClient {
  private readonly rpc: ServiceRpcClient

  /** rpc 为隔离传输替身；默认使用插件服务目录。 */
  constructor(rpc?: ServiceRpcClient) {
    this.rpc = rpc ?? new ServiceRpcClient(service_config('plugins', { timeout_ms: 1_800_000 }), 'plugins')
  }

  /** engine 为 codex/opencode；args 为已声明动作参数；signal 为上游取消信号。 */
  async call(engine: 'codex' | 'opencode', args: Record<string, unknown>, signal?: AbortSignal): Promise<{ ok: boolean; text: string; [key: string]: unknown }> {
    const deadline = AbortSignal.timeout(1_800_000)
    const combined = signal === undefined ? deadline : AbortSignal.any([signal, deadline])
    const result = await this.rpc.call(`server_${engine}`, args, combined)
    if (typeof result.ok !== 'boolean' || typeof result.text !== 'string')
      throw new Error(`${engine} 编码插件回执无效`)
    return result as { ok: boolean; text: string; [key: string]: unknown }
  }

  /** engine/args 为编码引擎及任务参数；signal 为主人格取消信号，只取消本次作业 ID。 */
  async run_job(engine: 'codex' | 'opencode', args: Record<string, unknown>, signal?: AbortSignal): Promise<{ ok: boolean; text: string }> {
    if (signal?.aborted) return { ok: false, text: '编码任务在提交前已取消' }
    const jobId = crypto.randomUUID().replaceAll('-', '')
    let started: { ok: boolean; text: string; [key: string]: unknown }
    try {
      started = await this.call(engine, { ...args, action: 'interactive_start', jobId,
        operation: args.action === 'resume' ? 'resume' : 'run' })
    } catch (error) {
      return { ok: false, text: `启动回执未知，原作业 ${jobId}，未重新提交：${String(error)}` }
    }
    if (!started.ok) return { ok: false, text: started.text }
    for (;;) {
      if (signal?.aborted) {
        try {
          const cancelled = await this.call(engine, { action: 'interactive_cancel', jobId })
          return { ok: false, text: `任务已请求取消：${String(cancelled.state)}` }
        } catch (error) {
          return { ok: false, text: `取消结果未知，原作业 ${jobId}：${String(error)}` }
        }
      }
      let status: { ok: boolean; text: string; [key: string]: unknown }
      try {
        status = await this.call(engine, { action: 'interactive_status', jobId })
      } catch (error) {
        return { ok: false, text: `作业 ${jobId} 状态未知，未重新提交：${String(error)}` }
      }
      if (status.state === 'done') return { ok: true, text: status.text }
      if (['failed', 'cancelled', 'unknown', 'rejected'].includes(String(status.state)))
        return { ok: false, text: `${String(status.error ?? status.text ?? status.state)}（作业 ${jobId}）` }
      await new Promise<void>(resolve => setTimeout(resolve, 1_000))
    }
  }
}
