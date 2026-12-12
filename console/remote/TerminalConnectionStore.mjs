/**
 * 终端管理桥接：从终端服务取清单与管理信息，从 Facts 取设备状态。
 * 参数 facts 为设备事实客户端，core 为固定 Core HTTP 端点工厂。
 * Core 经统一终端网关转发管理动作，GUI 不接触管理令牌和私有配置。
 */

export class TerminalConnectionStore {
  /** facts 为只读状态接口；core 为返回 Core 客户端的工厂。 */
  constructor({ facts, core }) { this.facts = facts; this.core = core }

  /** method/path/data 为固定管理动作；终端鉴权与响应限制由 Core 和统一传输层执行。 */
  async request_json(method, path, data) {
    const kinds = { '/v1/devices': 'devices', '/v1/health': 'health',
      '/v1/deviceTypes': 'types', '/v1/device': 'device', '/v1/pair': 'pair',
      '/v1/device/reserve': 'reserve', '/v1/commands': 'command' }
    let kind = kinds[path]
    let id = ''
    if (!kind && method === 'GET' && path.startsWith('/v1/commands/')) {
      kind = 'result'
      id = path.slice('/v1/commands/'.length)
      if (!/^[A-Za-z0-9_-]{1,96}$/.test(id)) throw new Error('命令编号无效')
    }
    if (!kind || !this.core) throw new Error('终端管理动作未登记')
    const query = `?kind=${kind}${id ? `&id=${encodeURIComponent(id)}` : ''}`
    const result = await this.core().client.request(method, '/core/terminal' + query, data, 35000)
    if (result.ok !== true) throw new Error('终端管理器未确认请求')
    return result
  }

  /** 无参数；只查询 Core 终端管理装配状态，不读取本地配置。 */
  async configuration() {
    const result = await this.core().client.request('GET', '/core/terminal?kind=configuration')
    if (result.ok !== true || typeof result.configured !== 'boolean') throw new Error('终端配置回执无效')
    return result.configured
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
