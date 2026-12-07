/** 功能：运行源码或构建产物的真实管理RPC；参数为临时服务地址、模式，不访问本地记忆。 */
import assert from 'node:assert/strict'
const [base, mode] = process.argv.slice(2)
const { ServiceRpcClient } = await import(`../kernel/transport/ServiceRpcClient.${mode === 'source' ? 'ts' : 'js'}`)
const client = new ServiceRpcClient({ base_url: base, api_key: 'fixture', timeout_ms: 10000 }, 'memory')
const stats = await client.admin('stats')
assert.equal(stats.timeline.entries, 1)
assert.equal(stats.timeline.dir, 'remote')
const cleared = await client.admin('clear', { target: 'graph' })
assert.equal(cleared.target, 'graph')
assert.equal((await client.admin('stats')).graph.people, 2)
assert.equal((await client.call('memory_days')).days.length, 1)
console.log(JSON.stringify({ ok: true, mode }))
