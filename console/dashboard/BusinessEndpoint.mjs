/**
 * 业务端点查询。参数cfg为注册配置、fetcher为HTTP、key为密钥；只请求已登记的固定路径。
 * Relay模式走真实任务报文，节点在线不能替代后台协议探活。
 */
export class BusinessEndpoint {
  /** cfg为固定端点；fetcher默认fetch；key只在请求头使用。 */
  constructor(cfg, fetcher = fetch, key = '') {
    this.cfg = cfg
    this.fetcher = fetcher
    this.headers = key ? { Authorization: `Bearer ${key}` } : {}
  }

  /** path 为已开放的只读状态路径；返回业务 JSON。 */
  async read_status(path) {
    if (!['/health', '/snapshot', '/state/status'].includes(path)) throw Error('只允许只读状态查询')
    if (this.cfg.transport !== 'relay') return this.request('GET', path)
    if (path === '/state/status') throw Error('微信状态未配置直连接口')
    const capability = this.cfg.relayCapability
    if (!['crawlerCenter', 'webCollection', 'scheduler', 'video'].includes(capability)) {
      throw Error('未配置业务能力')
    }
    const catalog = await this.request('GET', '/capabilities')
    if (!catalog.capabilities?.some(row => row.name === capability && row.nodes > 0 && row.capacity > 0)) {
      throw Error('远端业务能力尚未上线')
    }
    let task = await this.request('POST', '/tasks', {
      capability, input: { method: 'GET', path: path === '/health' ? '/health' : '/v1/snapshot' },
      timeoutMs: 15000,
    })
    const id = task.id
    if (typeof id !== 'string') throw Error('中转任务协议无效')
    const deadline = Date.now() + 17000
    while (!['done', 'failed', 'expired', 'cancelled'].includes(task.status)) {
      if (Date.now() > deadline) throw Error('远端业务查询超时')
      await new Promise(resolve => setTimeout(resolve, 350))
      task = await this.request('GET', '/tasks/' + encodeURIComponent(id))
    }
    if (task.status !== 'done' || task.payload?.status !== 200) throw Error('远端业务不可用')
    return task.payload.body
  }

  /** target 为通知来源，enabled 为开关值；写入 Facts 状态服务。 */
  async set_notification_preference(target, enabled) {
    if (this.cfg.transport === 'relay') throw Error('微信状态未配置直连接口')
    return this.request('POST', '/state/notification-preference', { target, enabled })
  }

  /** method/path/body 为固定业务请求，timeoutMs 默认为 5000。 */
  async request(method, path, body, timeoutMs = 5000) {
    const url = new URL(this.cfg.baseURL)
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash)
      throw Error('业务地址非法')
    const target = url.href.replace(/\/$/, '') + path
    const res = await this.fetcher(target, {
      method, headers: { ...this.headers, 'Content-Type': 'application/json' },
      ...(body ? { body: JSON.stringify(body) } : {}),
      redirect: 'error', signal: AbortSignal.timeout(timeoutMs),
    })
    if (!res.ok) { await res.body?.cancel(); throw Error(`HTTP ${res.status}`) }
    return res.json()
  }
}
