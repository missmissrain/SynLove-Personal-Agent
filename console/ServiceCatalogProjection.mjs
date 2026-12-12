/** 功能：为控制台投影统一 ServiceCatalog 的服务端点。
 * 实现：Core 引导地址由受管启动器注入，其余端点由 Core HTTP 目录发布。
 * 注册参数：project 为兼容调用参数；env 为进程环境，必须提供 Core 引导地址。
 */

export class ServiceCatalogProjection {
  /** project 为兼容参数；env 必须包含启动器注入的 Core 两个地址。 */
  constructor(project, env = process.env) {
    this.env = env
    const baseURL = env.SYNLOVE_CORE_BASE_URL
    const webURL = env.SYNLOVE_CORE_WEBURL
    if (!baseURL || !webURL) throw new Error('Core 引导地址未由启动器注入')
    this.data = { services: { core: {
      baseURL, webURL,
      management: env.SYNLOVE_CORE_MANAGEMENT || 'managed',
      timeoutSeconds: Number(env.SYNLOVE_CORE_TIMEOUT_SECONDS || 240),
      apiKeyEnv: env.SYNLOVE_CORE_API_KEY_ENV || 'SYNLOVE_CORE_API_KEY',
    } } }
    this.ready = false
  }

  /** value 为 Core 发布的脱敏服务目录；协议核对后替换启动引导快照。 */
  update(value) {
    if (value?.ok !== true || value.service !== 'core' || value.protocol !== 1 ||
        !value.services || typeof value.services !== 'object' || Array.isArray(value.services))
      throw new Error('Core 服务目录协议无效')
    this.data = { services: value.services }
    this.ready = true
  }

  /** name 为已登记服务名；返回服务配置副本。 */
  service(name) {
    return this.data.services?.[name] ?? {}
  }

  /** name/field 为服务与端点字段；返回环境覆盖或目录登记值。 */
  url(name, field) {
    const override = name === 'core' && this.ready ? undefined
      : this.env[`SYNLOVE_${name.toUpperCase()}_${field.toUpperCase()}`]
    const value = override ?? this.service(name)[field]
    if (!value) throw new Error(`${name}.${field} 未在 ServiceCatalog 登记`)
    return String(value).replace(/\/$/, '')
  }
}
