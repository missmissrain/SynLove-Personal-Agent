/** 功能：运行源码或构建产物的真实管理RPC；参数为临时服务地址、模式，不访问本地记忆。 */
import assert from 'node:assert/strict'
const [base, mode] = process.argv.slice(2)
const { ServiceRpcClient } = await import(`../kernel/transport/ServiceRpcClient.${mode === 'source' ? 'ts' : 'js'}`)
const client = new ServiceRpcClient({ base_url: base, api_key: 'fixture', timeout_ms: 10000 }, 'plugins')
const stats = await client.admin('stats')
assert.equal(stats.timeline.entries, 1)
assert.equal(stats.timeline.dir, 'remote')
const expected = { timeline_days: 1, last_day: '1970-01-01', graph: 2 }
const { timeline_updated_at, graph_updated_at, ...overview } = await client.admin('overview')
assert.deepEqual(overview, expected)
const { DashboardStore } = await import('../console/dashboard/DashboardStore.mjs')
const dashboard = new DashboardStore({ project: 'unavailable-project', env: {
  SYNLOVE_PLUGINS_BASE_URL: base, SYNLOVE_PLUGINS_API_KEY: 'fixture',
} })
const { data } = await dashboard.read_snapshot('memory')
const { graph_updated_at: snapshotGraphUpdatedAt, ...summary } = data
assert.deepEqual(summary, { service: 'memory', protocol: 1, ...expected, timeline_updated_at })
assert.ok(Number.isSafeInteger(snapshotGraphUpdatedAt) && snapshotGraphUpdatedAt > 0)
assert.ok(snapshotGraphUpdatedAt <= graph_updated_at)
dashboard.env.SYNLOVE_PLUGINS_API_KEY = 'denied'
assert.equal(await dashboard.read_snapshot('memory'), null)
const cleared = await client.admin('clear', { target: 'graph' })
assert.equal(cleared.target, 'graph')
assert.equal((await client.admin('stats')).graph.people, 2)
assert.equal((await client.call('memory_days')).days.length, 1)
console.log(JSON.stringify({ ok: true, mode }))
