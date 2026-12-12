/** 功能：验证本地记忆模型统一调用 Models 服务。
 * 实现：源码和发布产物使用隔离 HTTP 替身，核对目标地址与模型候选。
 * 注册参数：无；测试不请求真实模型。
 */
import assert from 'node:assert/strict'
import test from 'node:test'

/** path 为待核查模块；执行一次本地模型补全并核对公共接口。 */
async function check_module(path) {
  const mod = await import(path)
  const requests = []
  const model = mod.create_memory_model({ engine: 'gemma', modelhub_url: 'http://127.0.0.1:19080',
    fetch_impl: async (url, init) => {
      requests.push({ url, body: JSON.parse(init.body) })
      return Response.json({ ok: true, text: '已归档' })
    },
  })
  assert.match(model.label, /Gemma/)
  assert.equal(await model.complete('整理对话'), '已归档')
  assert.equal(requests[0].url, 'http://127.0.0.1:19080/v1/config/infer')
  assert.equal(requests[0].body.provider, 'gemma-local')
  assert.equal(requests[0].body.text, '整理对话')
}

test('源码本地记忆模型请求 Models', async () => {
  await check_module('../backend/packages/webhook/webhook-weixin/src/memory/memoryModel.ts')
})

test('发布产物本地记忆模型请求 Models', async () => {
  await check_module('../backend/packages/webhook/webhook-weixin/lib/types/memory/memoryModel.js')
})
