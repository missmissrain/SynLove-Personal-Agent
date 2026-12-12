/**
 * GUI终端桥接隔离测试：验证权威设备读取、单次派单及 Core 固定路由。
 * 无注册参数；仅使用随机回环端口，不启动 SynLove、不使用真实凭据。
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { TerminalConnectionStore } from '../console/remote/TerminalConnectionStore.mjs'
import { TerminalConnectionRoutes } from '../console/remote/TerminalConnectionRoutes.mjs'

/** handler 为测试终端回执，run 为测试主体；Core 替身只接受固定终端路由。 */
async function with_manager(handler, run, facts) {
  const root = mkdtempSync(join(tmpdir(), 'synloveGuiTest'))
  const server = createServer((req, res) => {
    assert.equal(req.headers.authorization, 'Bearer isolatedTest')
    const url = new URL(req.url, 'http://127.0.0.1')
    assert.equal(url.pathname, '/v1/core/terminal')
    const paths = { devices: '/v1/devices', health: '/v1/health', types: '/v1/deviceTypes',
      device: '/v1/device', pair: '/v1/pair', reserve: '/v1/device/reserve',
      command: '/v1/commands', result: '/v1/commands/' + url.searchParams.get('id') }
    if (url.searchParams.get('kind') === 'configuration') {
      res.end('{"ok":true,"configured":true}')
      return
    }
    req.url = paths[url.searchParams.get('kind')]
    assert.ok(req.url)
    handler(req, res)
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const core = () => ({ client: { async request(method, path, data) {
    const response = await fetch(`http://127.0.0.1:${server.address().port}/v1${path}`, {
      method, headers: { Authorization: 'Bearer isolatedTest', 'Content-Type': 'application/json' },
      ...(data === undefined ? {} : { body: JSON.stringify(data) }),
    })
    return response.json()
  } } })
  try { await run(new TerminalConnectionStore({ facts, core }), root) }
  finally {
    server.closeAllConnections()
    await new Promise(resolve => server.close(resolve))
    rmSync(root, { recursive: true, force: true })
  }
}

test('设备清单取管理器字段，在线状态使用 Facts', async () => {
  await with_manager((req, res) => {
    const reply = req.url === '/v1/devices'
      ? { ok: true, devices: [{ id: 'first', enabled: 1, identityReady: true, name: '当前名称', online: false }] }
      : req.url === '/v1/health'
        ? { ok: true, relayConnected: true, notificationsConfigured: true } : { ok: true, kinds: ['android'], transports: [] }
    res.end(JSON.stringify(reply))
  }, async store => {
    const data = await store.list_devices()
    assert.equal(data.onlineCount, 1)
    assert.equal(data.devices[0].name, '当前名称')
    assert.equal(data.devices[0].status, 'online')
    assert.equal(data.relayConnected, true)
    assert.equal(data.notificationsConfigured, true)
    assert.ok(!JSON.stringify(data).includes('isolatedTest'))
  }, { async request_json(method, path) {
    assert.equal(method, 'GET')
    assert.equal(path, '/v1/facts/devices')
    return { service: 'facts', protocol: 1, value: { devices: [
      { id: 'first', enabled: true, identityReady: true, online: true, name: '旧名称' },
    ] } }
  } })
})

test('GUI 仅向 Core 查询终端配置状态', async () => {
  await with_manager(() => { throw Error('不应请求终端私有配置') }, async store => {
    assert.equal(await store.configuration(), true)
  })
})

test('Facts 不可用时旧管理在线标记不进入页面，编辑信息仍可读', async () => {
  await with_manager((req, res) => {
    const reply = req.url === '/v1/devices'
      ? { ok: true, devices: [{ id: 'first', enabled: 1, identityReady: true, online: true,
        status: 'online', settings: { codex: true } }] }
      : req.url === '/v1/health'
        ? { ok: true, relayConnected: true } : { ok: true, kinds: [], transports: [] }
    res.end(JSON.stringify(reply))
  }, async store => {
    const data = await store.list_devices()
    assert.equal(data.onlineCount, null)
    assert.equal(data.devices[0].status, 'unknown')
    assert.equal(data.devices[0].online, null)
    assert.equal(data.devices[0].settings.codex, true)
    assert.equal(data.notificationsConfigured, false)
  }, { async request_json() { throw new Error('Facts HTTP 503') } })
})

test('探活只提交一次并查询同一指令结果', async () => {
  let posts = 0, polls = 0
  await with_manager((req, res) => {
    if (req.method === 'POST') { posts++; res.end(JSON.stringify({ ok: true, id: 'probeId' })) }
    else {
      assert.equal(req.url, '/v1/commands/probeId')
      polls++
      res.end(JSON.stringify({ ok: true, state: polls > 1 ? 'done' : 'queued',
        result: { ok: true, protocol: 'synlove-terminal-v1' } }))
    }
  }, async store => {
    const reply = await store.probe_device('first')
    assert.equal(reply.available, true)
    assert.equal(posts, 1)
    assert.equal(polls, 2)
  })
})

test('预登记仅转发登记字段，不能声明在线或注入公钥', async () => {
  await with_manager((req, res) => {
    let text = ''
    req.on('data', chunk => { text += chunk })
    req.on('end', () => {
      const data = JSON.parse(text)
      assert.equal(req.url, '/v1/device/reserve')
      assert.equal(data.kind, 'android')
      assert.equal(data.parentId, 'gateway')
      assert.equal(data.publicKey, undefined)
      assert.equal(data.online, undefined)
      res.end('{"ok":true}')
    })
  }, async store => {
    await store.register_device({ deviceId: 'phone', name: 'phone', kind: 'android',
      transport: 'adb', parentId: 'gateway', online: true, publicKey: 'untrusted' })
  })
})

test('GUI 不开放任意管理路径或外部 URL', async () => {
  await with_manager((_req, res) => res.end('{"ok":true}'), async store => {
    for (const path of ['http://example.com', '/v1/instance/release', '/v1/commands/../health']) {
      await assert.rejects(store.request_json('GET', path), /未登记|命令编号无效/)
    }
  })
})

test('GUI路由拒绝跨站写入与外部Host', () => {
  const route = new TerminalConnectionRoutes({}, 3082)
  assert.equal(route.check_request({ method: 'POST', headers: {
    host: '127.0.0.1:3082', origin: 'https://example.com', 'content-type': 'application/json',
  } }), false)
  assert.equal(route.check_request({ method: 'GET', headers: { host: 'example.com:3082' } }), false)
  assert.equal(route.check_request({ method: 'POST', headers: {
    host: '127.0.0.1:3082', origin: 'http://127.0.0.1:3082', 'content-type': 'application/json',
  } }), true)
})
