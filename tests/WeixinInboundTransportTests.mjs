/** 功能：真实HTTP验证微信发布协调器的入站通讯、拒绝跳转和失败状态。
 * 注册参数：node --test运行；仅在随机回环端口使用夹具，不接真实微信或模型。
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { InboundCoordinator } from '../backend/packages/webhook/webhook-weixin/lib/types/coordination/inboundCoordinator.js'

class WeixinInboundTransportFixture {
  /** status为HTTP响应码；创建真实监听及最小状态仓储，保留实际协调器分发。 */
  async start_server(status = 200) {
    this.received = []
    this.states = []
    this.server = createServer(async (req, res) => {
      let data = ''
      for await (const chunk of req) data += chunk
      this.received.push({ path: req.url, value: data ? JSON.parse(data) : null })
      if (req.url === '/redirected') {
        res.writeHead(200, { 'Content-Type': 'application/json' })
        return res.end('{"ok":true}')
      }
      // 每轮夹具立即拆除监听，禁止客户端池保留可被下一轮随机端口误复用的连接。
      res.writeHead(status, { 'Content-Type': 'application/json', Location: '/redirected', Connection: 'close' })
      res.end(JSON.stringify({ ok: status === 200 }))
    })
    this.server.listen(0, '127.0.0.1')
    await once(this.server, 'listening')
    this.old = { ingress: process.env.DSH_WEIXIN_INGRESS, url: process.env.DSH_CHANNEL_GATEWAY_URL }
    process.env.DSH_WEIXIN_INGRESS = 'gateway'
    process.env.DSH_CHANNEL_GATEWAY_URL = `http://127.0.0.1:${this.server.address().port}`
    this.coordinator = new InboundCoordinator({
      store: {
        get_delivery: async () => ({ status: 'received' }),
        update_delivery: async (id, state) => { this.states.push(state); return true },
        get_session_id: async () => 'fixture-session',
      },
      host: { create_agent: () => { throw new Error('不得在微信连接器运行人格') } },
    })
  }

  /** 无参数；经发布实现注入中文消息，不替代HTTP、JSON及入站状态逻辑。 */
  inject_message() {
    return this.coordinator.inject_message({ delivery_id: 'fixture-delivery', user_id: 'fixture-user',
      text: '你好，测试入站', context_token: 'fixture-context', media: [], received_at: Date.now() })
  }

  /** 无参数；释放协调器与监听并恢复环境变量，避免污染其他套件。 */
  async close_server() {
    await this.coordinator?.dispose()
    this.server?.closeAllConnections()
    await new Promise(resolve => this.server.close(resolve))
    for (const [key, value] of [['DSH_WEIXIN_INGRESS', this.old.ingress], ['DSH_CHANNEL_GATEWAY_URL', this.old.url]]) {
      if (value === undefined) delete process.env[key]
      else process.env[key] = value
    }
  }
}

test('微信实际发布入口经公共HTTP转发中文消息，成功后才记injected', async () => {
  const fixture = new WeixinInboundTransportFixture()
  await fixture.start_server()
  try {
    await fixture.inject_message()
    assert.deepEqual(fixture.states, ['routing', 'injected'])
    assert.equal(fixture.received.length, 1)
    assert.equal(fixture.received[0].path, '/v1/inbound/weixin')
    assert.deepEqual(fixture.received[0].value, { text: '你好，测试入站', sender: 'fixture-user',
      session: 'fixture-session', meta: { contextToken: 'fixture-context', deliveryId: 'fixture-delivery' } })
  } finally { await fixture.close_server() }
})

test('网关拒绝或跳转不标成功，不跳往其他路径', async () => {
  for (const status of [401, 302]) {
    const fixture = new WeixinInboundTransportFixture()
    await fixture.start_server(status)
    try {
      await assert.rejects(fixture.inject_message(), error => status === 401
        ? /HTTP 401/.test(error.message)
        : /redirect/i.test(String(error.cause?.message)), '必须收到真实HTTP拒绝，网络失败不能冒充覆盖')
      assert.deepEqual(fixture.states, ['routing'])
      assert.equal(fixture.received.length, 1)
    } finally { await fixture.close_server() }
  }
})
