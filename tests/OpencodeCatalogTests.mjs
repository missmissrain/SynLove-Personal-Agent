/** 功能：验证微信 OpenCode 桥只使用 ServiceCatalog 注入的地址。
 * 实现：加载源模块与发布产物，检查环境地址和缺失地址失败。
 * 注册参数：无。测试不连接 OpenCode 服务。
 */
import assert from 'node:assert/strict'
import test from 'node:test'

async function check_module(path) {
  const mod = await import(path)
  const old = process.env.OPENCODE_SERVER_URL
  delete process.env.OPENCODE_SERVER_URL
  try {
    assert.throws(() => new mod.OpencodeBridge({}, async () => {}), /ServiceCatalog/)
    process.env.OPENCODE_SERVER_URL = 'http://127.0.0.1:19096'
    const bridge = new mod.OpencodeBridge({}, async () => {})
    assert.equal(bridge.server_url, 'http://127.0.0.1:19096')
  } finally {
    if (old === undefined) delete process.env.OPENCODE_SERVER_URL
    else process.env.OPENCODE_SERVER_URL = old
  }
}

test('源模块要求目录注入 OpenCode 地址', async () => {
  await check_module('../backend/packages/webhook/webhook-weixin/src/coordination/opencodeBridge.ts')
})

test('发布产物要求目录注入 OpenCode 地址', async () => {
  await check_module('../backend/packages/webhook/webhook-weixin/lib/types/coordination/opencodeBridge.js')
})
