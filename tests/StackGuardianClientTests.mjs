/**
 * 功能：验证控制台整栈守护请求只经过 Facts HTTP 端点。
 * 实现：以端点替身核对读写方法和固定路径。
 * 注册参数：node --test 自动运行，无外部服务。
 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { StackGuardianClient } from '../console/StackGuardianClient.mjs'

test('整栈守护控制台客户端只请求 Facts 固定路径', async () => {
  const calls = []
  const client = new StackGuardianClient(() => ({ client: {
    /** method/path/body 为 HTTP 请求参数；记录并返回原始状态。 */
    async request(method, path, body) { calls.push({ method, path, body }); return { ok: true } },
  } }))
  await client.request('snapshot')
  await client.request('control', { action: 'stop' })
  assert.deepEqual(calls, [
    { method: 'GET', path: '/facts/stack', body: undefined },
    { method: 'POST', path: '/facts/stack/control', body: { action: 'stop' } },
  ])
})
