/** 功能：真实HTTP验证Core探针经公共客户端提交通道服务，不读取接收方私有日志。
 * 注册参数：Node原生测试；使用随机端口和临时环境，不连接真实Core/Channels。
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { setTimeout as delay } from 'node:timers/promises'
import { ChannelProbeClient } from '../kernel/transport/ChannelProbeClient.ts'

test('Core探针批量HTTP使用登记地址及内部鉴权', async () => {
  const saved = { base: process.env.SYNLOVE_CHANNELS_BASE_URL, key: process.env.SYNLOVE_CHANNELS_API_KEY }
  const calls = []
  const server = createServer(async (request, response) => {
    const chunks = []
    for await (const chunk of request) chunks.push(chunk)
    const body = JSON.parse(Buffer.concat(chunks).toString('utf8'))
    calls.push({ path: request.url, key: request.headers.authorization, body })
    response.setHeader('Content-Type', 'application/json')
    response.end(JSON.stringify({ ok: true, service: 'channels', protocol: 1, accepted: body.events.length }))
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  try {
    process.env.SYNLOVE_CHANNELS_BASE_URL = `http://127.0.0.1:${server.address().port}/v1`
    process.env.SYNLOVE_CHANNELS_API_KEY = 'fixture-internal'
    const events = [0, 1].map(index => ({ at: new Date().toISOString(), scope: 'inbound',
      event: 'message.inject', data: { delivery_id: 'fixture-' + index } }))
    for (const row of events) ChannelProbeClient.enqueue_event(row)
    const until = Date.now() + 4000
    while (!calls.length && Date.now() < until) await delay(20)
    assert.equal(calls.length, 1)
    assert.equal(calls[0].path, '/v1/probes/events')
    assert.equal(calls[0].key, 'Bearer fixture-internal')
    assert.deepEqual(calls[0].body, { events })
    await delay(30)
  } finally {
    for (const [key, value] of [['SYNLOVE_CHANNELS_BASE_URL', saved.base], ['SYNLOVE_CHANNELS_API_KEY', saved.key]]) {
      if (value === undefined) delete process.env[key]
      else process.env[key] = value
    }
    await new Promise(resolve => server.close(resolve))
  }
})
