/** 功能：为控制台读取统一 ServiceCatalog 的服务端点。
 * 实现：解析 serviceConfig.json、应用环境覆盖并拒绝缺失登记，不启动服务、不读业务库。
 * 注册参数：project 为项目根；env 为进程环境替身。
 */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

export class ServiceCatalogProjection {
  /** project 为项目根；env 为可选环境覆盖。 */
  constructor(project, env = process.env) {
    this.env = env
    this.path = env.SYNLOVE_SERVICE_CONFIG || join(project, 'config', 'serviceConfig.json')
    this.data = JSON.parse(readFileSync(this.path, 'utf8').replace(/^\uFEFF/, ''))
  }

  /** name 为已登记服务名；返回服务配置副本。 */
  service(name) {
    return this.data.services?.[name] ?? {}
  }

  /** name/field 为服务与端点字段；返回环境覆盖或目录登记值。 */
  url(name, field) {
    const override = this.env[`SYNLOVE_${name.toUpperCase()}_${field.toUpperCase()}`]
    const value = override ?? this.service(name)[field]
    if (!value) throw new Error(`${name}.${field} 未在 ServiceCatalog 登记`)
    return String(value).replace(/\/$/, '')
  }
}
