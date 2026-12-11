/** 功能：验证服务目录注入贯通源码和生成产物的真实 HTTP 请求。
 * 实现：随机端口假 RPC 服务、真实客户端和 HTTP；不访问生产服务或用户数据。
 * 注册参数：无；使用 Node 24 内置 TypeScript 加载。
 */
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { test } from 'node:test'

test('源码和运行产物均消费目录注入，鉴权与目标服务一致', async () => {
  const calls = []
  const server = createServer(async (req, res) => {
    let raw = ''
    for await (const chunk of req) raw += chunk
    const request = JSON.parse(raw)
    calls.push({ path: req.url, token: req.headers.authorization, request })
    res.setHeader('Content-Type', 'application/json')
    res.end(JSON.stringify(req.url === '/plugins/mcp'
      ? { jsonrpc: '2.0', id: request.id, result: { structuredContent: { days: [] } } }
      : { state: 'done', result: { result: {
        structuredContent: { cursor: '隔离游标', outbox: [] },
      } } }))
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const saved = {}
  try {
    for (const name of ['plugins', 'facts']) {
      for (const suffix of ['BASE_URL', 'API_KEY']) {
        const key = `SYNLOVE_${name.toUpperCase()}_${suffix}`
        saved[key] = process.env[key]
        process.env[key] = suffix === 'BASE_URL'
          ? `http://127.0.0.1:${server.address().port}/${name}${name === 'plugins' ? '' : '/v1'}`
          : `fixture-${name}`
      }
    }
    for (const [folder, ext] of [['src', 'ts'], ['lib/types', 'js']]) {
      const root = '../backend/packages/webhook/'
      const { MemoryRemoteClient } = await import(`${root}webhook-weixin/${folder}/memory/memoryRemoteClient.${ext}`)
      const { StateRemoteClient } = await import(`${root}webhook-weixin/${folder}/state/stateRemoteClient.${ext}`)
      const { QqStateRemoteClient } = await import(`${root}webhook-qq/${folder}/QqStateRemoteClient.${ext}`)
      assert.deepEqual(await new MemoryRemoteClient().list_days(), [])
      assert.equal(await new StateRemoteClient().get_cursor(), '隔离游标')
      assert.deepEqual(await new QqStateRemoteClient().list_pending(), [])
    }
    assert.equal(calls.length, 6)
    for (let i = 0; i < calls.length; i++) {
      const path = ['/plugins/mcp', '/facts/v1/facts/channels/weixin/rpc', '/facts/v1/facts/channels/qq/rpc'][i % 3]
      const name = i % 3 === 0 ? 'plugins' : 'facts'
      assert.equal(calls[i].path, path)
      assert.equal(calls[i].token, `Bearer fixture-${name}`)
    }
  } finally {
    for (const [key, value] of Object.entries(saved)) {
      if (value === undefined) delete process.env[key]
      else process.env[key] = value
    }
    await new Promise(resolve => server.close(resolve))
  }
})
