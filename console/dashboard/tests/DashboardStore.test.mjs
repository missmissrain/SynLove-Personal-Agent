/**
 * DashboardStore 只读聚合测试：服务快照和临时探针验证通道证据、任务缓存与后台动态。
 * 默认不访问生产目录、不查询 Windows 服务、不连接任何模型或消息平台。
 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync, existsSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { createServer } from 'node:http'
import { DashboardStore } from '../DashboardStore.mjs'

test('只展示主动服务任务状态与原始下次时间，不用日志推测计划', async t => {
  const f = fixture(t)
  f.store.tasks = async () => ({ rows: [{ id: 'proactive-skills', name: '自动沉淀 Skill', status: 'Ready',
    nextAt: '2026-11-04T03:00:00+08:00', rule: '每天 03:00', source: '主动行动服务' }], activities: [] })
  const result = await f.store.snapshot()
  assert.deepEqual(result.schedules.find(item => item.id === 'proactive-skills'), (await f.store.tasks()).rows[0])
  assert.ok(!result.schedules.some(row => row.id === 'maintenance-timeline'))
  assert.deepEqual(result.systemTasks, [])
})

test('新闻计划真的关闭时显示停用，查询失败显示未知而不沿用旧任务', async t => {
  const f = fixture(t)
  f.snapshots.digest.schedule = { hhmm: '08:55', enabled: 0 }
  assert.equal((await f.store.snapshot()).schedules.find(row => row.id === 'digest-schedule').status, 'Disabled')
  delete f.snapshots.digest
  assert.equal((await f.store.snapshot()).schedules.find(row => row.id === 'digest-schedule').status, 'Unknown')
})

/** 参数 t：测试上下文；构造临时状态和真实消费者证据，结束时仅清理此临时目录。 */
function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'synloveDashboard-'))
  const home = join(root, 'home')
  const runtime = join(root, 'runtime')
  mkdirSync(home)
  mkdirSync(runtime)
  t.after(() => rmSync(root, { recursive: true, force: true }))
  const snapshots = {
    channels: { weixin: 'connected', qq: 'connected' },
    reminders: { total: 0, rows: [], events: [] }, digest: { events: [] },
  }
  const names = { 8791: 'reminders', 8792: 'digest' }
  const fetcher = async value => {
    const url = new URL(value)
    const service = names[url.port]
    assert.equal(url.pathname, '/v1/snapshot')
    const data = snapshots[service]
    return data ? new Response(JSON.stringify({ service, protocol: 1, ...data })) : new Response('', { status: 503 })
  }
  const env = Object.fromEntries(Object.entries(names).map(([port, name]) =>
    [`SYNLOVE_${name.toUpperCase()}_BASE_URL`, `http://127.0.0.1:${port}/v1`]))
  const store = new DashboardStore({ project: root, home, facts: { async request_json(method, path) {
    assert.equal(method, 'GET')
    if (path.endsWith('/devices')) return { service: 'facts', protocol: 1, value: { devices: [] } }
    assert.equal(path, '/v1/facts/channels/connections')
    if (!snapshots.channels) throw new Error('Facts unavailable')
    return { service: 'facts', protocol: 1, value: snapshots.channels }
  } },
    tasks: async () => ({ rows: [], activities: [] }), env, fetcher })
  return { root, home, runtime, store, snapshots }
}

test('现有租约和 READY 证明已连接，读取不改变业务数据库', async t => {
  const f = fixture(t)
  const legacy = join(f.home, 'weixin-state.db')
  writeFileSync(legacy, '旧副本不可读取')
  const result = await f.store.snapshot()
  assert.deepEqual(result.channels.slice(0, 2).map(row => row.status), ['connected', 'connected'])
  assert.ok(!result.schedules.some(row => row.id === 'maintenance-timeline'))
  assert.equal(readFileSync(legacy, 'utf8'), '旧副本不可读取')
})

test('概览显示 Facts 发布的鉴权异常和断线，故障时清除旧结论', async t => {
  const f = fixture(t)
  await f.store.snapshot()
  f.snapshots.channels = { weixin: 'auth', qq: 'reconnecting' }
  assert.deepEqual((await f.store.snapshot()).channels.slice(0, 2).map(row => row.status), ['auth', 'reconnecting'])
  delete f.snapshots.channels
  assert.deepEqual((await f.store.snapshot()).channels.slice(0, 2).map(row => row.status), ['unknown', 'unknown'])
})

test('用户提醒和推送记录按真实字段展示，失败推送不能说成功', async t => {
  const f = fixture(t)
  f.snapshots.reminders = { total: 1, rows: [{ id: 1, text: '吃药', next_at: '2026-10-31 12:00:00', daily_at: '12:00' }], events: [] }
  f.snapshots.digest.events = [{ id: 1, created_at: '2026-10-30 08:00:00', channel: 'qq', ok: 0 }]
  const result = await f.store.snapshot()
  assert.equal(result.reminderTotal, 1)
  assert.equal(result.schedules.find(row => row.id === 'reminder-1').rule, '每天 12:00')
  assert.ok(result.activities.some(row => row.text === '新闻推送失败 · QQ'))
})

test('主动服务查询合并并发且缓存，不混入Windows守护任务', async t => {
  const f = fixture(t)
  let calls = 0
  f.store.tasks = async () => { calls++; return { rows: [{ id: 'proactive-skills', name: '技能复盘', source: '主动行动服务' }], activities: [] } }
  const results = await Promise.all(Array.from({ length: 12 }, () => f.store.snapshot()))
  assert.equal(calls, 1)
  assert.equal(results[0].systemTasks.length, 0)
  assert.ok(results[0].schedules.some(row => row.id === 'proactive-skills'))
})

test('缺数据库不创建文件，查询故障明确给出错误', async t => {
  const f = fixture(t)
  f.store.tasks = async () => { throw new Error('isolated failure') }
  delete f.snapshots.channels
  delete f.snapshots.reminders
  const result = await f.store.snapshot()
  assert.ok(result.errors.includes('主动任务服务暂不可用'))
  assert.equal(result.reminderTotal, null)
  assert.equal(result.channels[0].status, 'unknown')
  assert.equal(existsSync(join(f.runtime, 'reminders.db')), false)
  assert.equal(existsSync(join(f.runtime, 'newsDigest.db')), false)
})

test('酷狗状态来自实际探测结果，关闭功能时不发探测请求', async t => {
  const f = fixture(t)
  const config = join(f.root, 'kugou', 'config')
  mkdirSync(config, { recursive: true })
  const file = join(config, 'kugou.json')
  writeFileSync(file, JSON.stringify({ enabled: true, apiBase: 'http://music.example.test' }))
  let calls = 0
  f.store.musicProbe = async url => { calls++; assert.equal(url.hostname, 'music.example.test'); return true }
  assert.equal((await f.store.music_channel()).status, 'connected')
  f.store.musicProbe = async () => { throw new Error('offline') }
  assert.equal((await f.store.music_channel()).status, 'offline')
  writeFileSync(file, JSON.stringify({ enabled: false }))
  assert.equal((await f.store.music_channel()).status, 'disabled')
  assert.equal(calls, 1)
})

test('Facts 未装配时设备状态显示待确认', async t => {
  const f = fixture(t)
  delete f.store.facts
  assert.equal((await f.store.snapshot()).channels.find(row => row.id === 'remote').status, 'unknown')
})

test('设备状态优先使用 Facts 快照并校验协议身份', async t => {
  const f = fixture(t)
  mkdirSync(join(f.root, 'config'))
  writeFileSync(join(f.root, 'config', 'terminalConnection.json'), '{}')
  f.store.facts = { request_json: async (method, path) => {
    assert.equal(method, 'GET')
    assert.equal(path, '/v1/facts/devices')
    return { service: 'facts', protocol: 1, value: { devices: [
      { enabled: true, online: true }, { enabled: true, online: false },
    ] } }
  } }
  assert.equal((await f.store.snapshot()).channels.find(row => row.id === 'remote').label, '1 台在线')
  f.store.facts.request_json = async () => ({ service: 'other', protocol: 1, value: { devices: [] } })
  assert.equal((await f.store.snapshot()).channels.find(row => row.id === 'remote').status, 'unknown')
})

// 使用真正的HTTP端点验证公共传输，测试服务器不执行任何任务。
test('真实HTTP读取主动状态：暂停、阻断、失败和未配置明确区分', async t => {
  let value = { service: 'proactive', protocol: 1, running: true,
    activities: [{ id: 'skill-fixture', at: 1800000000000, text: '技能文件更新' }], jobs: [
    { name: 'skills', enabled: true, schedule: { type: 'daily', at: '03:30' }, nextAt: 1800000000 },
    { name: 'maintenance', enabled: false, schedule: { type: 'interval', minutes: 15 } },
    { name: 'rehearsal', enabled: true, blocked: true, schedule: { type: 'manual' } },
    { name: 'fixture', enabled: true, running: true, schedule: { type: 'manual' } },
    { name: 'failed', enabled: true, exitCode: -1, schedule: { type: 'manual' } },
  ] }
  const paths = []
  const server = createServer((req, res) => {
    paths.push([req.method, req.url]); assert.equal(req.headers.authorization, 'Bearer fixture')
    res.setHeader('Content-Type', 'application/json'); res.end(JSON.stringify({ ok: true, value }))
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(() => { server.closeAllConnections(); server.close() })
  const env = { SYNLOVE_PROACTIVE_BASE_URL: `http://127.0.0.1:${server.address().port}/v1`, SYNLOVE_PROACTIVE_API_KEY: 'fixture' }
  const store = new DashboardStore({ project: 'unavailable-project', env })
  const { rows, activities } = await store.proactive_tasks()
  assert.deepEqual(activities, value.activities)
  assert.equal(store.activities(null, null, null, activities)[0].kind, 'skill')
  assert.deepEqual(paths, [['GET', '/v1/status']])
  assert.deepEqual(rows.map(row => row.status), ['Ready', 'Disabled', 'blocked', 'running', 'Failed'])
  assert.equal(rows[0].nextAt, new Date(1800000000000).toISOString())
  assert.equal(rows[1].rule, '每 900 秒')
  assert.equal(rows[2].nextAt, null)
  value = { ...value, jobs: [], activities: [], iteration: null }
  assert.deepEqual(await store.proactive_tasks(), { rows: [], activities: [] })
  for (const patch of [{ service: 'other' }, { protocol: 2 }, { running: false }, { jobs: null }]) {
    const original = value; value = { ...value, ...patch }
    await assert.rejects(store.proactive_tasks(), /协议无效/); value = original
  }
  store.env.SYNLOVE_PROACTIVE_MANAGEMENT = 'disabled'
  await assert.rejects(store.proactive_tasks(), /未启用/)
})

test('主动服务掉线不保留成功缓存或退回系统任务查询', async t => {
  const f = fixture(t)
  f.store.tasks = async () => ({ rows: [{ id: 'proactive-skills' }], activities: [] })
  assert.equal((await f.store.system_tasks()).rows.length, 1)
  f.store.taskAt = 0
  f.store.tasks = async () => { throw Error('offline') }
  assert.deepEqual(await f.store.system_tasks(), { rows: [], activities: [], error: '主动任务服务暂不可用' })
})

test('概览的微信投递账本与出站队列读取状态服务专用接口', async t => {
  const server = createServer((req, res) => {
    if (req.method !== 'GET' || req.url !== '/v1/state/status') {
      res.writeHead(404).end()
      return
    }
    res.end(JSON.stringify({ service: 'state', protocol: 1,
      queue: [{ status: 'pending' }], delivery: { injected: 36 } }))
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(() => new Promise(resolve => server.close(resolve)))
  const store = new DashboardStore({ project: 'unavailable-project', env: {
    SYNLOVE_STATE_BASE_URL: 'http://127.0.0.1:' + server.address().port + '/v1',
  } })
  const result = await store.read_snapshot('state')
  assert.deepEqual(result?.data.delivery, { injected: 36 })
  assert.deepEqual(result?.data.queue, [{ status: 'pending' }])
})
