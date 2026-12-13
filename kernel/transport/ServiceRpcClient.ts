/**
 * 功能：统一Harness的服务HTTP/RPC提交、鉴权、轮询和失败传播，不持有业务数据。
 * 注册参数：options包含base_url、api_key和timeout_ms（默认30000毫秒）；service为错误来源名。
 * 实现：同一请求ID只提交一次；超时或未知终态不自动重做写操作，不跟随重定向。
 */
type Json = Record<string, unknown>
import { NodeHttpClient } from './NodeHttpClient.cjs'

export class ServiceRpcClient {
  private readonly base_url: string
  private readonly api_key: string
  private readonly timeout_ms: number
  private readonly service: string
  private readonly fetch_impl: (url: string, options?: RequestInit) => Promise<Response>

  /** options为所属服务端点与鉴权配置；service为调用来源，模型最长300秒、其余最长120秒。 */
  constructor(options: { base_url: string; api_key: string; timeout_ms?: number; fetch_impl?: typeof fetch }, service: string) {
    this.base_url = options.base_url.replace(/\/+$/, '')
    this.api_key = options.api_key
    this.timeout_ms = Math.max(1_000, Math.min(service === 'plugins' ? 1_800_000 : service === 'modelhub' ? 300_000 : 120_000,
                                               options.timeout_ms ?? 30_000))
    this.service = service
    this.fetch_impl = options.fetch_impl ?? NodeHttpClient.request
  }

  /** path为所属服务只读路径；返回JSON对象，网络与协议失败直接抛错。 */
  async get_json(path: string, signal?: AbortSignal): Promise<Json> {
    return await this.request(path, signal ? AbortSignal.any([signal, AbortSignal.timeout(this.timeout_ms)]) : AbortSignal.timeout(this.timeout_ms))
  }

  /** path/body为所属服务提交路径与参数；只提交一次并返回JSON对象。 */
  async post_json(path: string, body: Json, signal?: AbortSignal): Promise<Json> {
    return await this.request(path, signal ? AbortSignal.any([signal, AbortSignal.timeout(this.timeout_ms)]) : AbortSignal.timeout(this.timeout_ms), body)
  }

  /** name为MCP工具名，args为业务参数，signal可取消插件调用；返回结构化结果，失败抛错。 */
  async call(name: string, args: Json = {}, signal?: AbortSignal): Promise<Json> {
    if (this.service === 'plugins') {
      const reply = await this.request('/mcp', signal ?? AbortSignal.timeout(this.timeout_ms), { jsonrpc: '2.0', id: 1,
        method: 'tools/call', params: { name, arguments: args } })
      if (reply.error) throw new Error(`插件 MCP ${name} 失败`)
      const result = reply.result as Json | undefined
      if (result?.isError === true) {
        const content = result.content as Array<{ text?: string }> | undefined
        throw new Error(content?.map(item => item.text ?? '').join('\n') || `插件 ${name} 执行失败`)
      }
      if (result?.structuredContent === null || typeof result?.structuredContent !== 'object'
          || Array.isArray(result.structuredContent))
        throw new Error(`插件 ${name} 响应协议无效`)
      return result.structuredContent as Json
    }
    return this.execute('/rpc', { jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: args } })
  }

  /** action与args为所属服务管理参数；通过独立管理路径，不伪装成模型工具或自动重试。 */
  async admin(action: string, args: Json = {}): Promise<Json> {
    if (this.service !== 'plugins') throw new Error('管理动作只由插件服务提供')
    const reply = await this.request('/v1/memory/admin', AbortSignal.timeout(this.timeout_ms), {
      ...args, action, requestId: `memory-${crypto.randomUUID()}`,
    })
    if (reply.ok !== true || reply.value === null || typeof reply.value !== 'object'
        || Array.isArray(reply.value))
      throw new Error('记忆管理响应协议无效')
    return reply.value as Json
  }

  /** path/message为固定提交协议；沿同一ID查询回执，保留未知结果并限制整轮时间。 */
  private async execute(path: string, message: Json): Promise<Json> {
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), this.timeout_ms)
    const key = `${this.service}-${crypto.randomUUID()}`
    try {
      let operation = await this.request(path, controller.signal, {
        requestId: key,
        message,
      })
      while (operation.state === 'running') {
        if (operation.id !== key) throw new Error(`${this.service} 服务操作ID不匹配`)
        await new Promise(resolve => setTimeout(resolve, 100))
        operation = await this.request(`/operations/${encodeURIComponent(key)}`, controller.signal)
      }
      if (operation.state !== 'done') throw new Error(`${this.service} 服务任务状态 ${String(operation.state)}`)
      const outer = operation.result as Json | undefined
      if (outer?.error) throw new Error(`${this.service} 服务RPC失败`)
      const result = (outer?.result as Json | undefined) ?? outer
      if (result?.isError === true) {
        const content = result.content as Array<{ text?: string }> | undefined
        throw new Error(content?.map(item => item.text ?? '').join('\n') || `${this.service} 服务业务调用失败`)
      }
      const value = result?.structuredContent
      if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new Error(`${this.service} 服务响应协议无效`)
      return value as Json
    } finally {
      clearTimeout(timer)
    }
  }

  /** path为固定协议路径，signal为整次调用取消信号，body存在时提交POST，否则只读GET。 */
  private async request(path: string, signal: AbortSignal, body?: Json): Promise<Json> {
    const response = await this.fetch_impl(this.base_url + path, {
      method: body === undefined ? 'GET' : 'POST', signal, redirect: 'error',
      headers: { 'Content-Type': 'application/json',
        ...this.api_key === '' ? {} : { Authorization: `Bearer ${this.api_key}` } },
      ...body === undefined ? {} : { body: JSON.stringify(body) },
    })
    if (!response.ok) throw new Error(`${this.service} 服务${body === undefined ? '轮询 ' : ''}HTTP ${response.status}`)
    return await response.json() as Json
  }
}
