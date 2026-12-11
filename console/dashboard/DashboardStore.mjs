/**
 * DashboardStore：只读汇总后台动态、用户提醒、主动服务任务和既有微信/QQ 消费者状态。
 * 构造参数 project：链路根目录；tasks：主动任务查询器。
 * 默认每 60 秒缓存主动服务任务；不创建连接器、不修改业务库。
 */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { ServiceRpcClient } from '../../kernel/transport/ServiceRpcClient.js'
import { BusinessEndpoint } from './BusinessEndpoint.mjs'

export class DashboardStore {
  /** 参数 options：项目根目录、状态目录和可选依赖；初始化仅用于展示的读取游标与缓存。 */
  constructor({ project, tasks, facts, env = process.env, fetcher = fetch } = {}) {
    this.project = project
    this.tasks = tasks ?? (() => this.proactive_tasks())
    this.facts = facts
    this.env = env
    this.fetcher = fetcher
    this.taskCache = null
    this.taskAt = 0
    this.taskPending = null
  }

  /** 参数 file/fallback：JSON 文件及失败默认值；读取配置时不向界面暴露整个原文。 */
  read_json(file, fallback = {}) {
    try { return JSON.parse(readFileSync(file, 'utf8').replace(/^\uFEFF/, '')) } catch { return fallback }
  }

  /** 通过 Facts 获取通道状态，界面仅映射展示文字。 */
  async channels() {
    let states
    try {
      const source = await this.facts.request_json('GET', '/v1/facts/channels/connections')
      if (source.service === 'facts' && source.protocol === 1) states = source.value
    } catch { /* 上游不可用时显示未知。 */ }
    const labels = { auth: '需要登录', connected: '已连接', offline: '未连接',
      reconnecting: '连接异常', unconfigured: '未配置', unknown: '待确认' }
    return [['weixin', '微信'], ['qq', 'QQ 机器人']].map(([id, name]) => {
      const status = Object.hasOwn(labels, states?.[id]) ? states[id] : 'unknown'
      return { id, tab: id, name, status, label: labels[status],
        detail: states ? labels[status] : '通道事实服务暂不可用' }
    })
  }

  /** 无参数；通过公共传输只读主动服务登记状态，不查询Windows任务或推测计划。 */
  async proactive_tasks() {
    const { cfg, key } = this.endpoint('proactive')
    const client = new ServiceRpcClient({ base_url: cfg.baseURL, api_key: key, timeout_ms: 5000 }, 'proactive')
    const { value: data, ok } = await client.request('/status', AbortSignal.timeout(5000))
    if (ok !== true || data?.service !== 'proactive' || data.protocol !== 1 || data.running !== true || !Array.isArray(data.jobs))
      throw Error('主动服务状态协议无效')
    const rows = data.jobs.map(job => {
      if (typeof job.name !== 'string' || typeof job.enabled !== 'boolean' || !job.schedule) throw Error('主动任务协议无效')
      const plan = job.schedule
      return { id: 'proactive-' + job.name, name: job.description || job.name, source: '主动行动服务',
        status: job.running ? 'running' : job.blocked ? 'blocked' : !job.enabled ? 'Disabled' : Number.isInteger(job.exitCode) && job.exitCode !== 0 ? 'Failed' : 'Ready',
        nextAt: Number(job.nextAt) > 0 ? new Date(job.nextAt * 1000).toISOString() : null,
        rule: plan.type === 'daily' ? `每天 ${plan.at}` : plan.type === 'interval'
          ? `每 ${plan.seconds ?? Number(plan.minutes ?? 60) * 60} 秒` : '手动执行' }
    })
    return { rows, activities: data.activities ?? [] }
  }

  /** 无参数；合并并发主动服务查询，60 秒内复用结果，失败状态也明确返回。 */
  async system_tasks() {
    if (this.taskCache && Date.now() - this.taskAt < 60_000) return this.taskCache
    if (this.taskPending) return this.taskPending
    this.taskPending = Promise.resolve().then(() => this.tasks()).then(
      value => {
        const normalized = Array.isArray(value) ? { rows: value, activities: [] } : (value ?? {})
        return { ...normalized, error: null }
      },
      () => ({ rows: [], activities: [], error: '主动任务服务暂不可用' }),
    ).then(result => { this.taskCache = result; this.taskAt = Date.now(); return result })
      .finally(() => { this.taskPending = null })
    return this.taskPending
  }

  /** digest/reminders 为所属服务快照；按时间聚合各来源的活动。 */
  activities(digest, reminders, memory, proactive) {
    const items = []
    const add = (id, at, text, kind = 'system') => {
      const date = new Date(at)
      if (Number.isFinite(date.getTime()) && date.getFullYear() >= 2000) items.push({ id, at: date.toISOString(), text, kind })
    }
    for (const row of digest?.events ?? []) {
      add(`push-${row.id}`, row.created_at, `新闻推送${row.ok ? '成功' : '失败'} · ${row.channel === 'qq' ? 'QQ' : row.channel === 'weixin' ? '微信' : '消息通道'}`, 'push')
    }
    for (const row of reminders?.events ?? []) {
      add(`reminder-${row.id}`, row.fired_at, `提醒 #${row.id} 已执行投递流程`, 'push')
    }
    for (const row of proactive) add(row.id, row.at, row.text, 'skill')
    if (memory?.timeline_updated_at) add('timeline', memory.timeline_updated_at, '时间线记忆已更新', 'memory')
    if (memory?.graph_updated_at) add('graph', memory.graph_updated_at, '人物关系图谱已更新', 'memory')
    return items.sort((a, b) => Date.parse(b.at) - Date.parse(a.at)).slice(0, 12)
  }

  /** name 为业务服务名；按登记解析端点与进程环境覆盖。 */
  endpoint(name) {
    const cfgFile = this.env.SYNLOVE_SERVICE_CONFIG || join(this.project, 'config', 'serviceConfig.json')
    const cfg = this.read_json(cfgFile, {}).services?.[name]
    const prefix = `SYNLOVE_${name.toUpperCase()}`
    const override = this.env[`${prefix}_BASE_URL`]
    const registered = override || cfg?.baseURL
    if (!registered) throw Error(`${name}.baseURL 未在 ServiceCatalog 登记`)
    const baseURL = name === 'facts'
      ? registered.replace(/(?:\/v1)?\/$|\/v1$/, '') + '/v1'
      : registered
    const mode = this.env[`${prefix}_MANAGEMENT`] || (override ? 'external' : cfg?.management)
    if (!baseURL || mode === 'disabled') throw Error('业务服务未启用')
    const secrets = this.read_json(join(this.project, 'config', 'secrets.json'), {})
    const key = this.env[cfg?.apiKeyEnv || `${prefix}_API_KEY`] || (cfg?.apiKeyRef === 'backendService' ? secrets.backendService?.apiKey : '')
    const local = cfg?.transport !== 'relay' && ['127.0.0.1', 'localhost', '[::1]'].includes(new URL(baseURL).hostname)
    return { client: new BusinessEndpoint({ ...cfg, baseURL }, this.fetcher, key), local, cfg: { ...cfg, baseURL }, key }
  }

  /** name 为所属服务；失败返回 null，状态和业务快照均验证响应形状。 */
  async read_snapshot(name) {
    try {
      if (name === 'memory') {
        const { client, local } = this.endpoint('plugins')
        const response = await client.request('POST', '/v1/memory/admin', {
          requestId: `memory-overview-${crypto.randomUUID()}`, action: 'overview',
        })
        if (response?.ok !== true || !response.value || typeof response.value !== 'object')
          throw Error('记忆插件快照协议无效')
        return { data: { service: 'memory', protocol: 1, ...response.value }, local }
      }
      if (name === 'reminders' || name === 'digest') {
        const { client, local } = this.endpoint('plugins')
        const data = await client.request('GET', '/v1/snapshot/' + name)
        if (data?.service !== name || data.protocol !== 1) throw Error('插件快照身份不匹配')
        return { data, local }
      }
      const owner = name === 'state' ? 'facts' : name
      const { client, local } = this.endpoint(owner)
      const data = name === 'state'
        ? await client.request('GET', '/facts/channels/weixin/status')
        : await client.read_status('/snapshot')
      if (data?.service !== owner || data.protocol !== 1)
        throw Error('业务快照身份不匹配')
      return { data: name === 'state' ? data.value : data, local }
    } catch { return null }
  }

  /** snapshot 为提醒服务快照；将所属服务字段映射到调度页。 */
  reminders(snapshot) {
    const data = snapshot?.data
    if (!Number.isSafeInteger(data?.total) || !Array.isArray(data.rows))
      return { total: null, rows: [], error: '用户提醒服务暂不可用' }
    return { total: data.total, rows: data.rows.map(row => ({
      id: `reminder-${row.id}`, name: row.text, nextAt: row.next_at,
      rule: row.daily_at ? `每天 ${row.daily_at}` : '一次性', status: 'pending',
      source: snapshot.local ? '用户提醒' : '远程定时任务',
    })), error: null }
  }

  /** 无参数；读取终端管理器的当前设备结论。 */
  async remote_channel() {
    const value = { id: 'remote', tab: 'remote', name: '远程连接' }
    if (!this.facts)
      return { ...value, status: 'unknown', label: '待确认', detail: 'Facts 服务未装配' }
    try {
      const source = await this.facts.request_json('GET', '/v1/facts/devices')
      if (source.service !== 'facts' || source.protocol !== 1 || !Array.isArray(source.value?.devices))
        throw new Error('终端事实协议版本不匹配')
      const devices = source.value.devices
      const online = devices.filter(row => row.online === true && row.enabled === true).length
      return { ...value, status: online ? 'connected' : 'offline', label: `${online} 台在线`,
        detail: `已登记 ${devices.length} 台设备` }
    } catch {
      return { ...value, status: 'unknown', label: '待确认', detail: '终端管理服务暂不可用' }
    }
  }

  /** plan 为新闻服务计划；缺失或无效时显示未知。 */
  news_schedule(plan) {
    const row = { id: 'digest-schedule', name: '每日新闻', source: '爬虫中心',
      rule: '计划待确认', status: 'Unknown', nextAt: null }
    if (!plan || !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(plan.hhmm ?? '')) return row
    const enabled = plan.enabled === 1 || plan.enabled === true
    return { ...row, rule: `每天 ${plan.hhmm}`, status: enabled ? 'Ready' : 'Disabled',
      nextLabel: enabled ? plan.hhmm : '已停用' }
  }

  /** 无参数；返回展示快照，所有查询只读，不复制业务调度器或消费者状态。 */
  async snapshot() {
    const [system, digest, reminderState, channels, remote, memory] = await Promise.all([
      this.system_tasks(), this.read_snapshot('digest'),
      this.read_snapshot('reminders'), this.channels(), this.remote_channel(), this.read_snapshot('memory'),
    ])
    const reminders = this.reminders(reminderState)
    channels.push(remote)
    return {
      at: new Date().toISOString(), activities: this.activities(digest?.data, reminderState?.data, memory?.data, system.activities), channels,
      schedules: [...reminders.rows, ...system.rows, this.news_schedule(digest?.data.schedule)],
      systemTasks: [],
      reminderTotal: reminders.total, errors: [reminders.error, system.error].filter(Boolean),
    }
  }
}
