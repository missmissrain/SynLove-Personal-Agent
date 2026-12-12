/**
 * 功能：向 Models 服务读取脱敏模型定价目录，供 Facts 计算观测费用。
 * 实现：只请求 ModelHub 的本机配置接口；将公开模型列表转换为历史统计格式。
 * 注册参数：base 为 ServiceCatalog 登记的 ModelHub 回环地址，缺省取进程注入值。
 */
import transport from '../../kernel/transport/NodeHttpClient.cjs'

const { NodeHttpClient } = transport

export class ModelCatalogClient {
  /** 参数 base 为 Models 服务根地址；缺失时拒绝隐式读取其配置文件。 */
  constructor(base = process.env.SYNLOVE_MODELHUB_BASE_URL) {
    if (!base) throw new Error('Models 服务地址未登记')
    const url = new URL(base)
    if (url.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname))
      throw new Error('模型定价目录仅允许本机服务地址')
    this.base = url.href.replace(/\/$/, '')
  }

  /** 无参数；读取 Models 脱敏目录，返回按 provider 标识索引的定价结构。 */
  async read_catalog() {
    const response = await NodeHttpClient.request(this.base + '/v1/config/models', {
      signal: AbortSignal.timeout(5000),
    })
    if (!response.ok) throw new Error(`Models 定价目录不可用：${response.status}`)
    const value = await response.json()
    if (!Array.isArray(value.providers)) throw new Error('Models 定价目录格式错误')
    const providers = Object.create(null)
    for (const item of value.providers) {
      if (!item || typeof item.id !== 'string' || !Array.isArray(item.models))
        throw new Error('Models provider 格式错误')
      providers[item.id] = { models: item.models.map(row => ({ id: row.id, pricing: row.pricing })) }
    }
    return { providers }
  }
}
