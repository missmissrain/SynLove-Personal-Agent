/** ModelHub 就绪查询回归，不读取本机模型文件或启动本地进程。 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { ServiceReadiness } from '../ServiceReadiness.mjs'

test('通过 ModelHub HTTP 查询模型服务身份和可用性', async () => {
  const calls = []
  const ready = new ServiceReadiness({
    modelhub: 'http://127.0.0.1:8810',
    fetcher: async (url) => {
      calls.push(url)
      return new Response(JSON.stringify({ ok: true, service: 'modelhub', protocol: 1,
        modelService: 'tts', available: true }), { status: 200 })
    },
  })
  assert.equal(await ready.assess('tts', { model: 'fixture' }), true)
  assert.equal(await ready.assess('tts', { model: 'fixture' }), true)
  assert.equal(calls.length, 1)
})

test('拒绝错误服务身份和不可用模型', async () => {
  const ready = new ServiceReadiness({
    modelhub: 'http://127.0.0.1:8810',
    fetcher: async () => new Response(JSON.stringify({ ok: true, service: 'other', protocol: 1,
      modelService: 'tts', available: true }), { status: 200 }),
  })
  assert.equal(await ready.assess('tts'), false)
  assert.equal(await ready.assess('unknown'), false)
})
