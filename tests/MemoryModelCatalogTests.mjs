/** 功能：验证 TypeScript 记忆模型只使用 ServiceCatalog 注入的地址。
 * 实现：直接加载源模块与发布产物，检查显式地址、环境地址和缺失地址行为。
 * 注册参数：无。测试不访问真实模型服务。
 */
import assert from 'node:assert/strict'
import test from 'node:test'

async function check_module(path) {
  const mod = await import(path)
  const old = process.env.GEMMA_LOCAL_BASE_URL
  delete process.env.GEMMA_LOCAL_BASE_URL
  try {
    assert.throws(() => mod.create_memory_model({ engine: 'gemma' }), /ServiceCatalog/)
    process.env.GEMMA_LOCAL_BASE_URL = 'http://127.0.0.1:19080/v1'
    const model = mod.create_memory_model({ engine: 'gemma' })
    assert.match(model.label, /gemma/i)
  } finally {
    if (old === undefined) delete process.env.GEMMA_LOCAL_BASE_URL
    else process.env.GEMMA_LOCAL_BASE_URL = old
  }
}

test('源模块拒绝未注入的本地模型地址', async () => {
  await check_module('../backend/packages/webhook/webhook-weixin/src/memory/memoryModel.ts')
})

test('发布产物拒绝未注入的本地模型地址', async () => {
  await check_module('../backend/packages/webhook/webhook-weixin/lib/types/memory/memoryModel.js')
})
