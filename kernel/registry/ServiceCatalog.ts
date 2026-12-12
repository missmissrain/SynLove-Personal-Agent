/** 功能：为 TypeScript 服务客户端提供统一服务地址与鉴权登记。
 * 实现：只消费 Python ServiceCatalog.apply_environment 注入的登记，不复制端口默认表；
 * 地址缺失时显式失败，测试可用 options 注入，不回退到其他服务。
 * 注册参数：service 为服务名；不读取数据库，不持有业务状态。
 */

type ServiceConfig = { base_url: string; api_key: string; timeout_ms: number }

/** 返回统一登记的服务配置；显式 options 仍可用于测试和远程部署。 */
export function service_config(service: string, options: {
  base_url?: string; api_key?: string; timeout_ms?: number
} = {}): ServiceConfig {
  if (!['core', 'plugins', 'memory', 'facts', 'channels', 'modelhub', 'proactive'].includes(service)) throw new Error(`未知服务登记：${service}`)
  const prefix = `SYNLOVE_${service.toUpperCase()}`
  const base_url = options.base_url ?? process.env[`${prefix}_BASE_URL`]
  if (!base_url) throw new Error(`${service} 缺少服务目录注入地址`)
  const url = new URL(base_url)
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
    throw new Error(`${service} 服务地址无效`)
  }
  return {
    base_url: base_url.replace(/\/+$/, ''),
    api_key: options.api_key ?? process.env[`${prefix}_API_KEY`] ?? '',
    timeout_ms: options.timeout_ms ?? 30_000,
  }
}
