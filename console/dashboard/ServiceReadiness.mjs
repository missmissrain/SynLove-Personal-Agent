/**
 * ModelHub 模型就绪查询。
 * 功能：通过统一 ModelHub HTTP 接口读取模型服务可用性，不读取本机文件、不启动进程。
 * 注册参数：modelhub 为 ModelHub 服务地址；fetcher 为可注入的 HTTP 客户端。
 */
import transport from '../../kernel/transport/NodeHttpClient.cjs'
const { NodeHttpClient } = transport

export class ServiceReadiness {
  /** 参数 modelhub 为 ModelHub 根地址；fetcher 为 HTTP 请求函数。 */
  constructor({ modelhub, fetcher = NodeHttpClient.request } = {}) {
    this.modelhub = String(modelhub ?? '').replace(/\/$/, '')
    this.fetcher = fetcher
    this.cache = new Map()
  }

  /** 参数 name/cfg 为模型服务名和目录配置；通过 ModelHub 查询就绪状态。 */
  async assess(name, cfg = {}) {
    if (!['tts', 'asr', 'llm'].includes(name) || !this.modelhub) return false
    const key = JSON.stringify([name, this.modelhub, cfg.model, cfg.management])
    const old = this.cache.get(key)
    if (old && Date.now() < old.until) return old.promise
    const record = { until: Date.now() + 30_000, promise: null }
    record.promise = this.query(name).catch(() => false).then(ready => {
      record.until = Date.now() + (ready ? 300_000 : 30_000)
      return ready
    })
    this.cache.set(key, record)
    return record.promise
  }

  /** 参数 name 为模型服务名；请求 ModelHub 固定就绪路由并校验服务身份。 */
  async query(name) {
    const url = `${this.modelhub}/v1/readiness?service=${encodeURIComponent(name)}`
    const response = await this.fetcher(url, {
      redirect: 'error', signal: AbortSignal.timeout(2500),
    })
    if (!response.ok) return false
    const body = await response.json()
    return body.ok === true && body.service === 'modelhub' && body.protocol === 1 &&
      body.modelService === name && body.available === true
  }
}
