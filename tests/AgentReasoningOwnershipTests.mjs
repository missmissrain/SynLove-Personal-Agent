/**
 * 功能：验证主人格与子人格的思考强度只来自 Core HTTP。
 * 实现：使用随机回环端口返回两角色档位，并核对服务失联时不沿用旧档位。
 * 注册参数：node --test；默认不读取实际配置或连接生产 Core。
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { AgentReasoning } from '../backend/packages/webhook/webhook-weixin/lib/types/agentTasks/AgentReasoning.js'

test('角色思考强度从 Core HTTP 读取并按角色分离', async t => {
  const server = createServer((req, res) => {
    assert.equal(req.url, '/v1/core/reasoning')
    res.setHeader('Content-Type', 'application/json')
    res.end(JSON.stringify({ ok: true, controls: [
      { key: 'reasoning.presenter', value: 'high' },
      { key: 'reasoning.worker', value: 'low' },
    ] }))
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(() => new Promise(resolve => server.close(resolve)))
  const old = process.env.SYNLOVE_CORE_BASE_URL
  process.env.SYNLOVE_CORE_BASE_URL = `http://127.0.0.1:${server.address().port}/v1`
  t.after(() => { if (old === undefined) delete process.env.SYNLOVE_CORE_BASE_URL
    else process.env.SYNLOVE_CORE_BASE_URL = old })
  assert.equal(await new AgentReasoning('presenter').read_level(), 'high')
  assert.equal(await new AgentReasoning('worker').read_level(), 'low')
})

test('Core 不可用时不复用本地配置或旧档位', async t => {
  const old = process.env.SYNLOVE_CORE_BASE_URL
  delete process.env.SYNLOVE_CORE_BASE_URL
  t.after(() => { if (old !== undefined) process.env.SYNLOVE_CORE_BASE_URL = old })
  assert.equal(await new AgentReasoning('presenter').read_level(), undefined)
})
