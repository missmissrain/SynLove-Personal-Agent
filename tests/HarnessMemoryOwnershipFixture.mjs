/** 功能：真实Harness构造/共享QQ记忆/管理/摘要/图谱到Python所属服务；参数为隔离地址、模式和用户目录。 */
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { join } from 'node:path'
const [base, mode, home] = process.argv.slice(2)
const branch = mode === 'source' ? 'src' : 'lib/types'
const suffix = mode === 'source' ? 'ts' : 'js'
const real_fetch = globalThis.fetch
globalThis.fetch = (url, options) => {
  if (!String(url).startsWith(base + '/')) throw new Error('fixture blocked external request')
  return real_fetch(url, options)
}
process.env.SYNLOVE_MEMORY_BASE_URL = base
process.env.SYNLOVE_MEMORY_API_KEY = 'fixture'
process.env.SYNLOVE_STATE_MODE = 'remote'
process.env.SYNLOVE_STATE_BASE_URL = base
process.env.DSH_HOME = home
process.env.DSH_MEMORY_ENGINE = 'gemma'
process.env.DSH_MEMORY_BACKUP_MODEL = ''
process.env.DSH_WEIXIN_PROBE_LOG = join(home, 'probe.jsonl')
process.env.SYNLOVE_MEMORY_TIMELINE_MODE = 'local' // 历史环境变量也不能恢复本地仓储。
const { MemoryRemoteClient } = await import(`../backend/packages/webhook/webhook-weixin/${branch}/memory/memoryRemoteClient.${suffix}`)
const { WeixinConnector } = await import(`../backend/packages/webhook/webhook-weixin/${branch}/runtime/weixinConnector.${suffix}`)
const { get_shared_memory } = await import(`../backend/packages/webhook/webhook-weixin/${branch}/memory/sharedMemory.${suffix}`)
const { start_graph_scheduler } = await import(`../backend/packages/webhook/webhook-weixin/${branch}/memory/graphScheduler.${suffix}`)
const ctx = { on: () => () => {}, get: () => undefined }
assert.throws(() => new WeixinConnector(ctx, { timeline_dir: home }), /memory服务配置/)
let initialized
const ensure = MemoryRemoteClient.prototype.ensure_center
MemoryRemoteClient.prototype.ensure_center = function () { return initialized = ensure.call(this) }
const connector = new WeixinConnector(ctx, { base_url: 'http://unused.invalid', token: 'fixture', workspace_path: home })
await initialized
MemoryRemoteClient.prototype.ensure_center = ensure
assert.ok(connector.timeline instanceof MemoryRemoteClient)
assert.equal(connector.timeline, connector.graph)
assert.equal(get_shared_memory().timeline, connector.timeline)
connector.store = { list_users: async () => [] }
const initial = await connector.memory_stats()
assert.equal(initial.timeline.entries, 1)
assert.equal(initial.graph.people, 2)
assert.equal(initial.timeline.dir, 'remote')
const client = connector.timeline
await connector.clear_memory('timeline')
const ts = Date.now() - 4 * 3600000
const entry = { id: 'one', ts, role: 'user', text: '我的朋友叫测试小林。', reasoning: '禁止保留' }
assert.equal(await get_shared_memory().timeline.append(entry), true)
assert.equal(await client.append(entry), false)
const date = client.day_key(ts)
assert.equal((await client.read_day(date)).entries[0].reasoning, undefined)
await client.update_summary(date, '原摘要')
await client.append({ ...entry, id: 'two', ts: ts + 1, text: '我喜欢摄影。' })
assert.ok((await client.days_needing_summary()).includes(date))
for (let i = 0; i < 3; i++) {
  assert.deepEqual(await client.summarize_due(async () => { throw new Error('fixture model unavailable') }), [])
}
assert.equal(await client.read_summary(date), '原摘要')
assert.deepEqual(await client.days_needing_summary(), [])
await client.append({ ...entry, id: 'three', ts: ts + 2 })
assert.deepEqual(await client.summarize_due(async () => ({ text: '新摘要' })), [date])
assert.equal(await client.read_summary(date), '新摘要')
let fail = true
let calls = 0
const scheduler = start_graph_scheduler({ graph: client, timeline: client, idle_ms: 1, auto_start: false,
  complete: async prompt => {
    calls++
    if (fail) throw new Error('fixture model unavailable')
    return prompt.includes('【角色') ? '无' : prompt.includes('整理成') ? '人物|测试小林|\n关系|主人|测试小林|朋友' : '无'
  } })
try {
  assert.equal(await scheduler.run_once(), undefined)
  assert.equal(await client.last_update_ms(), undefined)
  fail = false
  assert.ok(await scheduler.run_once())
  assert.equal(await client.last_update_ms(), ts + 2)
  const before = calls
  await client.append({ ...entry, id: 'same-ms', ts: ts + 2 })
  assert.ok(await scheduler.run_once())
  assert.ok(calls > before)
  assert.ok((await client.last_update_ids()).includes('same-ms'))
} finally { scheduler.stop() }
await connector.clear_memory('graph')
assert.equal((await connector.memory_stats()).graph.people, 2)
assert.equal(existsSync(join(home, 'timeline')), false)
assert.equal(existsSync(join(home, 'graph')), false)
console.log(JSON.stringify({ ok: true, mode }))
