/**
 * 终端管理桥接：从终端服务取清单与管理信息，从 Facts 取设备状态。
 * 参数 project 为主项目根目录，facts 为设备事实客户端；管理凭据来自私有配置。
 * 管理地址默认读取 ServiceCatalog.channels.terminalAdminURL，请求期限8秒，拒绝重定向和非回环地址。
 */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { ServiceCatalogProjection } from '../ServiceCatalogProjection.mjs'

export class TerminalConnectionStore {
  /** project 为主项目目录，facts 为只读状态接口。 */
  constructor({ project, facts }) { this.project = project; this.facts = facts }

  /** 无参数；读取私有桥接配置，校验管理端点，不向浏览器返回令牌。 */
  read_bridge() {
    const data = JSON.parse(readFileSync(join(this.project, 'config', 'terminalConnection.json'), 'utf8').replace(/^\uFEFF/, ''))
    const configured = data.adminURL
      ?? new ServiceCatalogProjection(this.project).url('channels', 'terminalAdminURL')
    const url = new URL(configured)
    if (url.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) ||
      url.username || url.password || url.search || url.hash || !['', '/'].includes(url.pathname) ||
      typeof data.adminToken !== 'string' || !data.adminToken) throw new Error('终端管理配置无效')
    return { ...data, adminURL: url.origin }
  }

  /** method/path/data为固定管理请求；不重试写操作，读取限制为1MiB。 */
  async request_json(method, path, data) {
    const cfg = this.read_bridge()
    const response = await fetch(`${cfg.adminURL}${path}`, {
      method, redirect: 'error', signal: AbortSignal.timeout(8000),
      headers: { Authorization: `Bearer ${cfg.adminToken}`, 'Content-Type': 'application/json' },
      ...(data === undefined ? {} : { body: JSON.stringify(data) }),
    })
    if (!response.ok) throw new Error(`终端管理请求失败（${response.status}）`)
    let size = 0
    const chunks = []
    for await (const chunk of response.body) {
      size += chunk.length
      if (size > 1048576) throw new Error('终端管理响应过大')
      chunks.push(chunk)
    }
    const result = JSON.parse(Buffer.concat(chunks).toString('utf8'))
    if (result.ok !== true) throw new Error('终端管理器未确认请求')
    return result
  }

  /** 无参数；合并终端清单与设备事实，事实不可用时保留登记操作。 */
  async list_devices() {
    const [inventory, health, types, states] = await Promise.all([
      this.request_json('GET', '/v1/devices'),
      this.request_json('GET', '/v1/health'),
      this.request_json('GET', '/v1/deviceTypes'),
      this.device_states(),
    ])
    const devices = inventory.devices.map(({ online, lastSeen, status, ...row }) => {
      const fact = states.get(row.id)
      if (!row.enabled) return { ...row, online: false, status: 'disabled' }
      if (!row.identityReady) return { ...row, online: false, status: 'reserved' }
      const current = fact?.enabled === true && fact.identityReady === true && typeof fact.online === 'boolean'
      return { ...row, online: current ? fact.online : null,
        status: current ? (fact.online ? 'online' : 'offline') : 'unknown' }
    })
    return { devices, relayConnected: health.relayConnected,
      notificationsConfigured: health.notificationsConfigured === true,
      onlineCount: devices.some(row => row.online === null) ? null : devices.filter(row => row.online).length,
      kinds: types.kinds, transports: types.transports }
  }

  /** 无参数；取得 Facts 的设备状态，协议或传输失败时返回空映射。 */
  async device_states() {
    try {
      const source = await this.facts.request_json('GET', '/v1/facts/devices')
      if (source.service !== 'facts' || source.protocol !== 1 || !Array.isArray(source.value?.devices))
        throw new Error('终端事实协议版本不匹配')
      return new Map(source.value.devices.map(row => [row.id, row]))
    } catch {
      return new Map()
    }
  }

  /** data为设备名称、启用与通知设置；只转发管理员可编辑字段。 */
  async save_device(data) {
    return this.request_json('POST', '/v1/device', {
      id: data.id, name: data.name, enabled: data.enabled, settings: data.settings,
    })
  }

  /** data为登记字段，pair表示生成配对文件；预留设备只执行登记。 */
  async register_device(data, pair = false) {
    return this.request_json('POST', pair ? '/v1/pair' : '/v1/device/reserve', {
      deviceId: data.deviceId, name: data.name, kind: data.kind,
      transport: data.transport, parentId: data.parentId,
    })
  }

  /** id为设备ID；提交一次固定协议探活，轮询同一指令，不重复派发。 */
  async probe_device(id) {
    const created = await this.request_json('POST', '/v1/commands', {
      deviceId: id, command: { type: 'probe' },
    })
    const deadline = Date.now() + 35000
    while (Date.now() < deadline) {
      const row = await this.request_json('GET', `/v1/commands/${encodeURIComponent(created.id)}`)
      if (row.state === 'done') return {
        available: row.result?.ok === true && row.result?.protocol === 'synlove-terminal-v1',
        requestId: created.id,
      }
      await new Promise(resolve => setTimeout(resolve, 300))
    }
    return { available: false, pending: true, requestId: created.id }
  }

  /** 无参数；被动读取管理器健康，不另起SSH探测或维护在线副本。 */
  async refresh_devices() { return this.request_json('GET', '/v1/health') }
}
