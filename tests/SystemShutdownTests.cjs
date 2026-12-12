/**
 * 功能：验证 Electron 完整退出只经本机控制台 HTTP 请求。
 * 实现：注入 fetch 替身检查固定动作、回执和非本机地址拒绝。
 * 注册参数：node --test；默认不连接真实服务，也不停止任何进程。
 */
const { test } = require('node:test')
const assert = require('node:assert/strict')
const { SystemShutdown } = require('../console/SystemShutdown.js')

test('完整退出只提交一次固定 quit 动作并核对 Facts 回执', async t => {
  const old = global.fetch
  const calls = []
  global.fetch = async (url, options) => {
    calls.push({ url: String(url), method: options.method, body: JSON.parse(options.body) })
    return { ok: true, json: async () => ({ ok: true, pid: 1234 }) }
  }
  t.after(() => { global.fetch = old })
  const shutdown = new SystemShutdown('http://127.0.0.1:3082', () => {})
  await shutdown.stop_system()
  assert.deepEqual(calls, [{ url: 'http://127.0.0.1:3082/api/service', method: 'POST',
    body: { action: 'quit' } }])
})

test('非本机目标与无效回执均拒绝报告完整退出成功', async t => {
  const old = global.fetch
  global.fetch = async () => ({ ok: true, json: async () => ({ ok: false }) })
  t.after(() => { global.fetch = old })
  await assert.rejects(new SystemShutdown('https://external.example', () => {}).stop_system(), /本机/)
  await assert.rejects(new SystemShutdown('http://127.0.0.1:3082', () => {}).stop_system(), /回执无效/)
})
