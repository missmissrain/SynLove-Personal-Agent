/**
 * 功能：核对 Facts 只从 Models HTTP 获取脱敏模型定价。
 * 实现：随机回环端口返回模型目录，并验证来源限制、结构和费用字段。
 * 注册参数：无；使用 Node 内置测试运行器。
 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { ModelCatalogClient } from './ModelCatalogClient.mjs'

class ModelCatalogClientTests {
  /** 无参数；启动一台只返回模型目录的本机假 Models 服务。 */
  static async start_server() {
    const server = createServer((request, response) => {
      assert.equal(request.url, '/v1/config/models')
      response.setHeader('content-type', 'application/json')
      response.end(JSON.stringify({ providers: [{ id: 'fixture', models: [
        { id: 'm1', pricing: { input: 1, output: 2 } },
      ] }] }))
    })
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
    return server
  }
}

test('Facts 通过 Models HTTP 获取脱敏定价', async () => {
  const server = await ModelCatalogClientTests.start_server()
  try {
    const base = `http://127.0.0.1:${server.address().port}`
    const catalog = await new ModelCatalogClient(base).read_catalog()
    assert.deepEqual(catalog.providers.fixture.models[0].pricing, { input: 1, output: 2 })
    assert.throws(() => new ModelCatalogClient('https://models.example'), /本机服务地址/)
  } finally {
    await new Promise(resolve => server.close(resolve))
  }
})
