/**
 * 服务探活回归：用本机隔离HTTP端口与假响应验证身份、路由与状态分类。
 * 默认不启动任何业务服务，不读取生产数据库，不连接模型或消息平台。
 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { ServiceProbe } from '../ServiceProbe.mjs'
import { BusinessEndpoint } from '../BusinessEndpoint.mjs'

const refused = async () => { throw Object.assign(new Error('offline'), { cause: { code: 'ECONNREFUSED' } }) }
const cfg = { baseURL: 'http://127.0.0.1:1/v1', management: 'managed' }

test('微信状态查询和开关写入使用固定 Facts HTTP 路径', async t => {
  const calls = []
  const server = createServer(async (req, res) => {
    const body = []
    for await (const chunk of req) body.push(chunk)
    calls.push({ method: req.method, url: req.url, key: req.headers.authorization,
      body: body.length ? JSON.parse(Buffer.concat(body)) : null })
    res.setHeader('Content-Type', 'application/json')
    res.end(req.method === 'GET' ? '{"queue":[],"delivery":{}}' : '{"ok":true}')
  })
  t.after(() => server.close())
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  const api = new BusinessEndpoint({ baseURL: `http://127.0.0.1:${server.address().port}/v1` }, fetch, 'fixture')
  assert.deepEqual(await api.request('GET', '/facts/channels/weixin/status'), { queue: [], delivery: {} })
  assert.deepEqual(await api.request('POST', '/facts/channels/weixin/notification-preference', { target: 'opencode', enabled: false }), { ok: true })
  await assert.rejects(api.read_status('/state/unknown'), /只允许/)
  assert.deepEqual(calls, [
    { method: 'GET', url: '/v1/facts/channels/weixin/status', key: 'Bearer fixture', body: null },
    { method: 'POST', url: '/v1/facts/channels/weixin/notification-preference', key: 'Bearer fixture',
      body: { target: 'opencode', enabled: false } },
  ])
})

test('Relay必须鉴权并检查指定能力；节点繁忙仍可用，缺能力或零容量显示灰灯', async () => {
  let caps = [{ name: 'tts', nodes: 1, capacity: 1, load: 1 }]
  const paths = []
  const probe = new ServiceProbe({ env: {}, secret: () => 'test-key',
    fetcher: async (url, init) => {
      paths.push(url.pathname)
      assert.equal(init.headers.Authorization, 'Bearer test-key')
      return new Response(JSON.stringify(url.pathname === '/v1/tasks'
        ? { tasks: [] } : { capabilities: caps }))
    } })
  const remote = { ...cfg, management: 'external', transport: 'relay', apiKeyRef: 'backendService' }
  assert.equal((await probe.probe_service('tts', remote)).available, true)
  assert.equal((await probe.probe_service('asr', remote)).available, false)
  caps = [{ name: 'chat', nodes: 1, capacity: 2, load: 0 }]
  assert.equal((await probe.probe_service('llm', remote)).available, true)
  caps = [{ name: 'chat', nodes: 1, capacity: 0 }]
  assert.equal((await probe.probe_service('llm', remote)).available, false)
  caps = []
  assert.equal((await probe.probe_service('tts', remote)).available, false)
  assert.ok(paths.every(path => ['/v1/capabilities', '/v1/tasks'].includes(path)))
  const denied = new ServiceProbe({ env: {},
    fetcher: async () => new Response('{}', { status: 401 }) })
  assert.equal((await denied.probe_service('tts', remote)).available, false)
})

test('Relay注册仍在线时，真实上游超时显示灰灯，后续成功才恢复', async () => {
  let tasks = [{ capability: 'tts', status: 'failed',
    error: 'handler_error: upstream_unreachable: timeout' }]
  const probe = new ServiceProbe({ env: {}, fetcher: async url =>
    new Response(JSON.stringify(url.pathname === '/v1/tasks' ? { tasks } :
      { capabilities: [{ name: 'tts', nodes: 1, capacity: 1 }] })) })
  const remote = { ...cfg, management: 'external', transport: 'relay' }
  assert.equal((await probe.probe_service('tts', remote)).available, false)
  tasks = [{ capability: 'tts', status: 'failed', error: 'handler_error: upstream_401' }]
  assert.equal((await probe.probe_service('tts', remote)).available, false)
  tasks.unshift({ capability: 'tts', status: 'running' })
  assert.equal((await probe.probe_service('tts', remote)).available, false)
  tasks.unshift({ capability: 'tts', status: 'done' })
  assert.equal((await probe.probe_service('tts', remote)).available, true)
})

test('业务服务按API前缀探活，身份正确才亮灯', async t => {
  const paths = []
  const server = createServer((req, res) => {
    paths.push(req.url)
    res.setHeader('Content-Type', 'application/json')
    res.end(JSON.stringify({ ok: true, service: 'state', protocol: 1 }))
  })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(() => new Promise(resolve => { server.close(resolve); server.closeAllConnections() }))
  const probe = new ServiceProbe({ env: {} })
  const config = { ...cfg, baseURL: `http://127.0.0.1:${server.address().port}/v1` }
  assert.equal((await probe.probe_service('state', config)).available, true)
  assert.equal((await probe.probe_service('memory', config)).available, false)
  assert.deepEqual(paths, ['/v1/health', '/v1/health'])
})

test('本地存储接口未监听时不冒充故障或可用', async () => {
  const probe = new ServiceProbe({ env: {}, fetcher: refused })
  const result = await probe.probe_service('session', { ...cfg, mode: 'local' })
  assert.equal(result.readiness, 'inactive')
  assert.equal(result.available, false)
  assert.equal((await probe.probe_service('session', { ...cfg, mode: 'remote' })).readiness, 'unavailable')
})

test('工具按需服务未启动时保留灰灯和等待调用说明', async () => {
  const probe = new ServiceProbe({ env: {}, fetcher: refused })
  const result = await probe.probe_service('plugins', { ...cfg, baseURL: 'http://127.0.0.1:8830' })
  assert.equal(result.readiness, 'pending')
  assert.equal(result.available, false)
})

test('统一插件服务按自身身份探活，不接受旧提醒身份', async () => {
  let body = { ok: true, service: 'plugins', protocol: 1 }
  const probe = new ServiceProbe({ env: {}, fetcher: async () => new Response(JSON.stringify(body)) })
  assert.equal((await probe.probe_service('plugins', { ...cfg, baseURL: 'http://127.0.0.1:8830' })).available, true)
  body = { ok: true, service: 'reminders', protocol: 1 }
  assert.equal((await probe.probe_service('plugins', { ...cfg, baseURL: 'http://127.0.0.1:8830' })).available, false)
})

test('按需服务依赖齐备即亮灯，缺依赖仍是灰灯', async () => {
  const probe = new ServiceProbe({ env: {}, fetcher: refused, readiness: { assess: async name => name === 'tts' } })
  const tts = await probe.probe_service('tts', { ...cfg, baseURL: 'http://127.0.0.1:7862/v1' })
  assert.equal(tts.readiness, 'standby')
  // 可用 ≠ 正在用：依赖与模型齐备、调用时能拉起，就算可用（绿灯）。
  assert.equal(tts.available, true)
  // ASR 依赖检查未通过，必须保持灰灯，不能因为"配置了"就报可用。
  assert.equal((await probe.probe_service('asr', cfg)).available, false)
})

test('TTS和ASR只有健康协议返回 ok=true 才亮绿灯', async () => {
  const probe = new ServiceProbe({ env: {}, fetcher: async url =>
    new Response(JSON.stringify(url.port === '7862'
      ? { ok: true, service: 'tts', protocol: 1, device: 'cpu' }
      : { ok: true, service: 'asr', protocol: 1, model: 'test' }), { status: 200 }) })
  assert.equal((await probe.probe_service('tts', { ...cfg, baseURL: 'http://127.0.0.1:7862/v1' })).available, true)
  assert.equal((await probe.probe_service('asr', { ...cfg, baseURL: 'http://127.0.0.1:8081/v1' })).available, true)
  const bad = new ServiceProbe({ env: {}, fetcher: async () =>
    new Response(JSON.stringify({ ok: false }), { status: 200 }) })
  assert.equal((await bad.probe_service('tts', { ...cfg, baseURL: 'http://127.0.0.1:7862/v1' })).available, false)
  const generic = new ServiceProbe({ env: {}, fetcher: async () =>
    new Response(JSON.stringify({ ok: true }), { status: 200 }) })
  assert.equal((await generic.probe_service('tts', { ...cfg, baseURL: 'http://127.0.0.1:7862/v1' })).available, false)
})

test('禁用服务不发请求；远程失联不判成本机待机', async () => {
  let calls = 0
  const probe = new ServiceProbe({ env: {}, fetcher: async () => { calls++; return refused() } })
  assert.equal((await probe.probe_service('plugins', { ...cfg, management: 'disabled' })).readiness, 'disabled')
  assert.equal(calls, 0)
  assert.equal((await probe.probe_service('plugins', { ...cfg, management: 'external' })).readiness, 'unavailable')
})

test('鉴权失败与身份错误不能伪装成正常服务', async () => {
  const probe = new ServiceProbe({ env: {}, fetcher: async () => new Response('{}', { status: 401 }) })
  const result = await probe.probe_service('state', cfg)
  assert.equal(result.available, false)
  assert.match(result.detail, /401/)
})

test('RSSHub和OpenCode使用各自健康接口，不使用通用health', async () => {
  const paths = []
  const probe = new ServiceProbe({ env: {}, fetcher: async url => {
    paths.push(url.pathname)
    return new Response(JSON.stringify({ healthy: true }))
  } })
  assert.equal((await probe.probe_service('opencode', cfg)).available, true)
  assert.equal((await probe.probe_service('rsshub', cfg)).available, true)
  assert.deepEqual(paths, ['/global/health', '/healthz'])
})

test('覆盖远程地址默认退出托管，不能显示本机待机', async () => {
  const probe = new ServiceProbe({ env: { SYNLOVE_PLUGINS_BASE_URL: 'http://example.invalid' }, fetcher: refused })
  assert.equal((await probe.probe_service('plugins', cfg)).readiness, 'unavailable')
})
