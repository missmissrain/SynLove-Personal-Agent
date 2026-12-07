/** 功能：让真实Harness客户端访问隔离Python服务；参数为服务名、地址、测试密钥，不访问生产。 */
import assert from 'node:assert/strict'
const [kind, base_url, api_key, mode = 'source'] = process.argv.slice(2)
const folder = mode === 'built' ? 'lib/types' : 'src'
const suffix = mode === 'built' ? 'js' : 'ts'
const { MemoryRemoteClient } = await import(`../backend/packages/webhook/webhook-weixin/${folder}/memory/memoryRemoteClient.${suffix}`)
const { StateRemoteClient } = await import(`../backend/packages/webhook/webhook-weixin/${folder}/state/stateRemoteClient.${suffix}`)
const { QqStateRemoteClient } = await import(`../backend/packages/webhook/webhook-qq/${folder}/QqStateRemoteClient.${suffix}`)
const options = { base_url, api_key, timeout_ms: 15000 }
if (kind === 'qqstateTimeout') {
  const client = new QqStateRemoteClient({ ...options, timeout_ms: 1000 })
  await assert.rejects(() => client.list_pending(), error => error.name === 'AbortError')
} else if (kind === 'qqstateFailure') {
  await assert.rejects(() => new QqStateRemoteClient(options).list_pending(), /轮询 HTTP 502/)
} else if (kind === 'memoryTimeout' || kind === 'stateTimeout') {
  const client = kind === 'memoryTimeout'
    ? new MemoryRemoteClient({ ...options, timeout_ms: 1000 })
    : new StateRemoteClient({ ...options, timeout_ms: 1000 })
  await assert.rejects(() => kind === 'memoryTimeout' ? client.list_days() : client.get_cursor(),
    error => error.name === 'AbortError')
} else if (kind === 'pagination') {
  const client = new MemoryRemoteClient(options)
  const days = await client.list_days()
  assert.equal(days.length, 101)
  assert.equal(days[0].date, '2020-01-01')
  assert.equal(days[100].date, '2020-04-10')
  assert.equal((await client.stats()).entries, 101)
} else if (kind === 'memoryFailure') {
  await assert.rejects(() => new MemoryRemoteClient(options).list_days(), /轮询 HTTP 502/)
} else if (kind === 'stateFailure') {
  await assert.rejects(() => new StateRemoteClient(options).get_cursor(), /轮询 HTTP 502/)
} else if (kind === 'memory') {
  const client = new MemoryRemoteClient(options)
  const entry = { id: `fixture-${mode}`, ts: 1000, role: 'user', text: '跨语言记忆实测' }
  assert.equal(await client.append(entry), true)
  assert.equal(await client.append(entry), false)
  assert.equal((await client.read_day('1970-01-01')).entries.find(item => item.id === entry.id).text, entry.text)
  assert.equal((await client.read_day('1970-01-01')).meta.last_ts, 1000)
  assert.deepEqual((await client.list_days()).map(item => item.date),
    ['1970-01-01', '2020-01-01', '2020-01-02', '2020-01-03', '2020-01-04'])
  assert.equal((await client.read_range('2020-01-01', '2020-01-04')).length, 4)
  const stats = await client.stats()
  assert.equal(stats.first_date, '1970-01-01')
  assert.equal(stats.last_date, '2020-01-04')
  assert.equal(stats.entries, mode === 'source' ? 5 : 6)
  assert.ok((await client.days_needing_summary()).includes('2020-01-01'))
  await assert.rejects(() => client.append({ ...entry, role: 'invalid' }))
} else if (kind === 'state') {
  const client = new StateRemoteClient(options)
  await client.set_meta('fixture', '跨语言状态实测')
  assert.equal(await client.get_meta('fixture'), '跨语言状态实测')
  await client.set_cursor('fixture-cursor')
  assert.equal(await client.get_cursor(), 'fixture-cursor')
} else if (kind === 'qqstate') {
  const client = new QqStateRemoteClient(options)
  const reply = { text: '隔离QQ队列', target: { kind: 'c2c', id: 'fixture' }, msgId: `fixture-${mode}` }
  const item = await client.enqueue(reply)
  assert.equal((await client.enqueue(reply)).id, item.id)
  assert.equal(item.msgId, reply.msgId)
  await client.mark_part_sent(item.id, 0)
  assert.deepEqual((await client.list_pending())[0].sent_parts, [0])
  await client.mark_sent(item.id)
  assert.deepEqual(await client.list_pending(), [])
  await assert.rejects(() => client.enqueue({ text: '' }), /reply/)
} else {
  throw new Error('未知测试场景')
}
console.log(JSON.stringify({ ok: true, service: kind }))
