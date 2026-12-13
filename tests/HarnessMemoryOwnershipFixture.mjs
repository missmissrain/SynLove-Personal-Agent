/** 功能：真实Harness构造/共享QQ记忆/管理/摘要/图谱到Python所属服务；参数为隔离地址、模式和用户目录。 */
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { join } from 'node:path'
const [base, mode, home, channel_base] = process.argv.slice(2)
const branch = mode === 'source' ? 'src' : 'lib/types'
const suffix = mode === 'source' ? 'ts' : 'js'
const real_fetch = globalThis.fetch
globalThis.fetch = (url, options) => {
  if (![new URL(base).origin, new URL(channel_base).origin].includes(new URL(url).origin))
    throw new Error('fixture blocked external request')
  return real_fetch(url, options)
}
process.env.SYNLOVE_PLUGINS_BASE_URL = base
process.env.SYNLOVE_PLUGINS_API_KEY = 'fixture'
process.env.SYNLOVE_FACTS_BASE_URL = base
process.env.SYNLOVE_CHANNELS_API_KEY = 'fixture'
process.env.SYNLOVE_CHANNELS_BASE_URL = channel_base.replace(/\/connectors$/, '')
process.env.DSH_HOME = home
process.env.DSH_MEMORY_ENGINE = 'gemma'
process.env.DSH_MEMORY_BACKUP_MODEL = ''
process.env.DSH_WEIXIN_PROBE_LOG = join(home, 'probe.jsonl')
process.env.SYNLOVE_MEMORY_TIMELINE_MODE = 'local' // 历史环境变量也不能恢复本地仓储。
const { MemoryRemoteClient } = await import(`../backend/packages/webhook/webhook-weixin/${branch}/memory/memoryRemoteClient.${suffix}`)
const { WeixinConnector } = await import(`../backend/packages/webhook/webhook-weixin/${branch}/runtime/weixinConnector.${suffix}`)
const { get_shared_memory, set_shared_memory } = await import(`../backend/packages/webhook/webhook-weixin/${branch}/memory/sharedMemory.${suffix}`)
const { ChannelConnectorClient } = await import('../kernel/transport/ChannelConnectorClient.ts')
const meta = await new ChannelConnectorClient(channel_base).bootstrap()
assert.equal(meta.service, 'channels')
assert.equal(JSON.stringify(meta).includes('fixture-owned-only'), false)
const shared = new MemoryRemoteClient()
set_shared_memory({ timeline: shared, graph: shared })
const ctx = { on: () => () => {}, get: () => undefined, effect: () => {} }
assert.throws(() => new WeixinConnector(ctx, { timeline_dir: home }), /memory服务配置/)
const connector = new WeixinConnector(ctx, { base_url: channel_base, token: meta.weixin.token, workspace_path: home })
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
await client.append({ ...entry, id: 'three', ts: ts + 2 })
assert.equal(await client.read_summary(date), '原摘要')
const request = await client.request_graph_backfill(14, true)
assert.equal(request.days, 14)
assert.equal(request.fullScan, true)
assert.deepEqual(await client.graph_backfill_status(), request)
assert.equal(await client.acknowledge_graph_backfill(request.id), true)
assert.equal(await client.graph_backfill_status(), null)
await connector.clear_memory('graph')
assert.equal((await connector.memory_stats()).graph.people, 2)
assert.equal(existsSync(join(home, 'timeline')), false)
assert.equal(existsSync(join(home, 'graph')), false)
console.log(JSON.stringify({ ok: true, mode }))
