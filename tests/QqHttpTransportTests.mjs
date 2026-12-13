/**
 * 功能：用真实回环 HTTP 验证 QQ 发布模块接入公共传输后的令牌与投递协议。
 * 实现：临时服务接收令牌、分段文本和媒体请求，检查编码、缓存及拒绝跳转；不访问 QQ 平台。
 * 注册参数：无，使用随机端口和临时媒体文件，结束后回收。
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { mkdtemp, writeFile, readFile, rm } from 'node:fs/promises'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { QqTokenProvider } from '../channels/connectors/qq/QqTokenProvider.ts'
import { QqSender } from '../channels/connectors/qq/QqSender.ts'

test('QQ 令牌并发只请求一次，中文分段与媒体完整投递，跳转不泄露凭据', async () => {
  const requests = []
  const server = createServer(async (request, response) => {
    const chunks = []
    for await (const chunk of request) chunks.push(chunk)
    const body = JSON.parse(Buffer.concat(chunks).toString('utf8'))
    requests.push({ path: request.url, auth: request.headers.authorization, body })
    if (request.url.startsWith('/redirect/')) {
      response.writeHead(307, { Location: '/unexpected-redirect' })
      response.end()
      return
    }
    response.setHeader('Content-Type', 'application/json')
    response.end(JSON.stringify(request.url.endsWith('/getAppAccessToken')
      ? { access_token: 'fixture-access-token', expires_in: 7200 }
      : request.url.endsWith('/files') ? { file_info: 'fixture-media' } : { id: 'fixture-message' }))
  })
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  const root = await mkdtemp(join(tmpdir(), 'synlove-qq-transport-'))
  const base = 'http://127.0.0.1:' + server.address().port
  try {
    const token = new QqTokenProvider({ appId: 'fixture', clientSecret: 'fixture', baseUrl: base })
    assert.deepEqual(await Promise.all([token.get(), token.get(), token.get()]), Array(3).fill('fixture-access-token'))
    assert.equal(requests.length, 1)
    const target = { userOpenid: '用户/a?' }
    assert.equal((await QqSender.send_text(token, target, '欣'.repeat(1201), 'inbound-id', base)).ok, true)
    assert.deepEqual(requests.slice(1).map(item => item.body.content.length), [1200, 1])
    assert.deepEqual(requests.slice(1).map(item => item.body.msg_seq), [1, 2])
    assert.ok(requests[1].path.includes(encodeURIComponent(target.userOpenid)))
    assert.equal(requests[1].auth, 'QQBot fixture-access-token')
    const file = join(root, 'fixture.wav')
    await writeFile(file, Buffer.from('fixture-media-bytes'))
    assert.equal((await QqSender.send_media(token, target, await readFile(file), 'fixture.wav', 'inbound-id', base)).ok, true)
    assert.equal(requests[3].body.file_data, Buffer.from('fixture-media-bytes').toString('base64'))
    assert.deepEqual(requests[4].body.media, { file_info: 'fixture-media' })
    const denied = new QqTokenProvider({ appId: 'fixture', clientSecret: 'fixture', baseUrl: base + '/redirect' })
    await assert.rejects(denied.get())
    assert.equal(requests.filter(item => item.path === '/unexpected-redirect').length, 0)
  } finally {
    server.closeAllConnections()
    await new Promise(resolve => server.close(resolve))
    await rm(root, { recursive: true, force: true })
  }
})
