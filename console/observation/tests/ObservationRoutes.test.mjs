/**
 * 观测 HTTP 真实路由测试：验证查询、评分、跨站拒绝和正文上限。
 * 注册参数 node --test；只使用随机回环端口和临时数据库。
 */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { mkdtemp, mkdir, writeFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { start_facts } from './FactsObservationFixture.mjs'
import { ObservationRecorder } from '../../../backend/packages/llm/llm/lib/index.js'
import { ObservationRoutes } from '../ObservationRoutes.mjs'

test('真实路由查询与评分成功，非法来源、格式、ID 和超大正文分别拒绝', async () => {
  const root = await mkdtemp(join(tmpdir(), 'synloveObservationRoutes-'))
  await mkdir(join(root, 'runtime'))
  await mkdir(join(root, 'config'))
  const traceId = 'a'.repeat(32)
  const spanId = 'b'.repeat(16)
  await writeFile(join(root, 'runtime', 'observations.jsonl'), JSON.stringify({
    traceId, spanId, kind: 'model', phase: 'end', status: 'ok', at: new Date().toISOString(), model: 'fake',
  }) + '\n')
  const probePath = join(root, 'runtime', 'llm-probe.log')
  const probeUsage = { kind: 'event', type: 'done', model: 'fake',
    usage: { input: 10, cacheRead: 5, output: 3, totalTokens: 18 } }
  await writeFile(probePath, [
    { ...probeUsage, at: new Date().toISOString() },
    { ...probeUsage, at: '2000-01-01T00:00:00Z' },
  ].map(JSON.stringify).join('\n') + '\n')
  await writeFile(join(root, 'config', 'modelConfig.json'), JSON.stringify({
    providers: { test: { models: [{ id: 'fake', pricing: { input: 1, cacheRead: 0.25, output: 2 } }] } },
  }))
  await writeFile(join(root, 'runtime', 'harness-run.log'), 'old line\n' + 'x'.repeat(600_000) + '\n第二行\n第三行')
  const facts = await start_facts(root)
  const routes = new ObservationRoutes(facts, 'http://127.0.0.1:3082')
  const server = createServer((req, res) => {
    if (!routes.handle(req, res, new URL(req.url, 'http://localhost'))) { res.writeHead(404); res.end() }
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const base = `http://127.0.0.1:${server.address().port}`
  const body = JSON.stringify({ traceId, spanId, score: 4, note: '真实 HTTP 评分' })
  const post = (headers, text = body) => fetch(`${base}/api/observations/score`, { method: 'POST', headers, body: text })
  try {
    const log = await (await fetch(base + '/api/logs?name=harness&lines=2')).json()
    assert.equal(log.exists, true)
    assert.equal(log.text, '第二行\\n第三行'.replace('\\n', '\n'))
    assert.equal((await (await fetch(base + '/api/logs?name=opencode')).json()).exists, false)
    assert.equal((await fetch(base + '/api/logs?name=../config/secrets.json')).status, 400)
    const usageResponse = await fetch(base + '/api/usage?days=7')
    assert.equal(usageResponse.status, 200)
    assert.deepEqual((await usageResponse.json()).total, {
      input: 10, output: 3, cacheRead: 5, totalTokens: 18, calls: 1, cost: 17.25 / 1_000_000,
    })
    assert.equal((await fetch(`${base}/api/observations`)).status, 200)
    assert.equal((await fetch(`${base}/api/observations/trends`)).status, 200)
    assert.equal((await fetch(`${base}/api/observations/detail?traceId=invalid`)).status, 400)
    assert.equal((await post({ 'Content-Type': 'application/json', Origin: 'http://evil.invalid' })).status, 403)
    assert.equal((await post({ 'Content-Type': 'text/plain' })).status, 415)
    assert.equal((await post({ 'Content-Type': 'application/json' }, '{bad')).status, 400)
    assert.equal((await post({ 'Content-Type': 'application/json' }, 'x'.repeat(9000))).status, 413)
    assert.equal((await post({ 'Content-Type': 'application/json', Origin: 'http://127.0.0.1:3082' })).status, 200)
    const detail = await (await fetch(`${base}/api/observations/detail?traceId=${traceId}`)).json()
    assert.equal(detail.spans[0].score.score, 4)
    assert.equal((await fetch(base + '/api/observations/score')).status, 405)
    const eventsPath = '/v1/facts/observations/events'
    const remoteTrace = 'c'.repeat(32)
    const record = { traceId: remoteTrace, spanId, kind: 'model', phase: 'end', at: new Date().toISOString(), status: 'ok' }
    assert.equal((await facts.request('POST', eventsPath, { record })).status, 403)
    process.env.SYNLOVE_FACTS_BASE_URL = facts.base + '/v1'
    process.env.SYNLOVE_OBSERVATION_MODE = 'remote'
    process.env.SYNLOVE_OBSERVATION_API_KEY = 'fixture-token'
    delete process.env.DSH_OBSERVATION_LOG
    delete process.env.DSH_LLM_PROBE_LOG
    delete process.env.DSH_WEIXIN_PROBE_LOG
    const dropped = ObservationRecorder.dropped
    ObservationRecorder.emit(record)
    await ObservationRecorder.flush()
    assert.equal(ObservationRecorder.dropped, dropped)
    assert.equal((await fetch(facts.base + '/v1/facts/observations', {
      headers: { Origin: 'http://evil.invalid' },
    })).status, 403)
    await facts.close()
    assert.equal((await fetch(base + '/api/observations')).status, 503)
    assert.equal((await fetch(base + '/api/usage')).status, 503)
    const restarted = await start_facts(root)
    try {
      const result = await restarted.request('GET', '/v1/facts/observations/detail?traceId=' + traceId)
      assert.equal(result.status, 200)
      assert.equal(result.value.spans[0].score.note, '真实 HTTP 评分')
      const remote = await restarted.request('GET', '/v1/facts/observations/detail?traceId=' + remoteTrace)
      assert.equal(remote.value.spans[0].status, 'ok')
    } finally {
      await restarted.close()
    }
  } finally {
    await new Promise(resolve => server.close(resolve))
    await facts.close()
    await rm(root, { recursive: true, force: true })
  }
})
