/**
 * 功能：验证微信 OpenCode 桥只把编码任务交给插件。
 * 实现：源模块与发布产物均注入假插件客户端，不依赖独立 OpenCode URL 或本机 CLI。
 * 注册参数：无；统一测试阶段使用 node:test 执行。
 */
import assert from 'node:assert/strict'
import test from 'node:test'

/** path 为桥模块路径；验证进程构造不自行解析 OpenCode 服务地址。 */
async function check_module(path) {
  const mod = await import(path)
  const old = process.env.OPENCODE_SERVER_URL
  delete process.env.OPENCODE_SERVER_URL
  try {
    const calls = []
    const client = { async call(engine, args) {
      calls.push({ engine, args })
      return { ok: true, text: '', state: 'cancelled' }
    } }
    const state = new Map([['oc_job:user', 'a'.repeat(32)]])
    const store = {
      async get_meta(key) { return state.get(key) },
      async set_meta(key, value) { state.set(key, value) },
    }
    const bridge = new mod.OpencodeBridge(store, async () => {}, undefined, 'test', client)
    assert.equal(await bridge.stop('user'), true)
    assert.equal(calls[0].engine, 'opencode')
    assert.equal(calls[0].args.action, 'interactive_cancel')
    assert.equal(state.get('oc_job:user'), '')
  } finally {
    if (old === undefined) delete process.env.OPENCODE_SERVER_URL
    else process.env.OPENCODE_SERVER_URL = old
  }
}

test('源模块将取消交给编码插件', async () => {
  await check_module('../backend/packages/webhook/webhook-weixin/src/coordination/opencodeBridge.ts')
})

test('发布产物将取消交给编码插件', async () => {
  await check_module('../backend/packages/webhook/webhook-weixin/lib/types/coordination/opencodeBridge.js')
})
