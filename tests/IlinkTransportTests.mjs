/** 功能：真实回环HTTP验证iLink公共传输、取消及令牌脱敏；注册参数无，不连接微信。 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { createRequire } from 'node:module'
import { WeixinTransport as IlinkClient } from '../channels/connectors/weixin/WeixinTransport.ts'

test('iLink通过公共HTTP、拒绝跳转、保留取消并隐藏上下文令牌', async () => {
  const { NodeHttpClient } = createRequire(import.meta.url)('../kernel/transport/NodeHttpClient.cjs')
  const original = NodeHttpClient.request
  const probePath = process.env.DSH_WEIXIN_PROBE_LOG
  delete process.env.DSH_WEIXIN_PROBE_LOG
  const records = []
  let calls = 0, redirect = false
  NodeHttpClient.request = (...args) => { calls++; return original(...args) }
  const server = createServer(async (request, response) => {
    const chunks = []
    for await (const chunk of request) chunks.push(chunk)
    records.push({ path: request.url, headers: request.headers, body: Buffer.concat(chunks).toString() })
    if (redirect) {
      response.writeHead(302, { Location: '/must-not-follow' })
      response.end()
      return
    }
    response.writeHead(200, { 'Content-Type': 'application/json' })
    response.end(JSON.stringify(request.url.endsWith('/sendmessage')
      ? { ret: -2, errmsg: 'fixture rejection' } : { ret: 0, msgs: [], get_updates_buf: 'next' }))
  })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  try {
    const client = new IlinkClient({ base_url: `http://127.0.0.1:${server.address().port}`,
      token: 'fixture-api-token', timeout_ms: 2000, long_poll_timeout_ms: 2000 })
    assert.equal((await client.get_updates('cursor')).get_updates_buf, 'next')
    assert.equal(records[0].headers.authorization, 'Bearer fixture-api-token')
    assert.equal(JSON.parse(records[0].body).get_updates_buf, 'cursor')
    const token = 'fixture-context-secret-complete-value'
    await assert.rejects(client.send_message({ to_user_id: 'fixture-user', text: 'fixture', context_token: token }), error => {
      assert.equal(error.rate_limited, true)
      assert.equal(error.retryable, true)
      assert.ok(!error.message.includes(token))
      assert.ok(!error.message.includes(token.slice(0, 12)))
      return true
    })
    const controller = new AbortController()
    controller.abort()
    await assert.rejects(client.get_updates('canceled', controller.signal), error => error.name === 'AbortError')
    assert.equal(records.length, 2)
    redirect = true
    await assert.rejects(client.get_updates('redirect'))
    assert.equal(records.length, 3)
    assert.ok(records.every(row => row.path.startsWith('/ilink/bot/')))
    assert.equal(calls, 4)
  } finally {
    NodeHttpClient.request = original
    if (probePath === undefined) delete process.env.DSH_WEIXIN_PROBE_LOG
    else process.env.DSH_WEIXIN_PROBE_LOG = probePath
    server.closeAllConnections()
    await new Promise(resolve => server.close(resolve))
  }
})
