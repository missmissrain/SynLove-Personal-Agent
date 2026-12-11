/** 功能：验证安卓配对页面只转发终端服务生成的二维码。实现：回环 HTTP 检查响应与跨源隔离。注册参数：随机本机端口。 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { TerminalConnectionRoutes } from '../TerminalConnectionRoutes.mjs'

test('安卓配对响应直接采用终端服务交付的二维码', async () => {
  const result = { ok: true, bundle: { kind: 'android', transport: 'direct', deviceId: 'phone' },
    qrImage: 'data:image/png;base64,fixture', expiresSeconds: 600 }
  let calls = 0
  const store = { async register_device(data, pair) {
    assert.deepEqual(data, { deviceId: 'phone' })
    assert.equal(pair, true)
    calls += 1
    return result
  } }
  let routes
  const server = createServer((req, res) => {
    const url = new URL(req.url, `http://${req.headers.host}`)
    if (!routes.handle_request(req, res, url)) res.writeHead(404).end()
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  routes = new TerminalConnectionRoutes(store, server.address().port)
  try {
    const url = `http://127.0.0.1:${server.address().port}/api/remote/pair`
    const response = await fetch(url, { method: 'POST',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ deviceId: 'phone' }) })
    assert.equal(response.status, 200)
    assert.deepEqual(await response.json(), result)
    const refused = await fetch(url, { method: 'POST',
      headers: { 'Content-Type': 'application/json', Origin: 'https://elsewhere.example' },
      body: JSON.stringify({ deviceId: 'phone' }) })
    assert.equal(refused.status, 403)
    assert.equal(calls, 1)
  } finally {
    await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()))
  }
})
