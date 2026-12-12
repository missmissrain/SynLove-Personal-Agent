/** 功能：验证 Harness 记忆客户端通过统一插件服务访问真实时间线与管理入口。
 * 实现：源码及构建产物各运行一次，只允许访问测试回环地址。
 * 注册参数：base 为隔离插件服务地址，mode 为 source 或 built。
 */
import assert from 'node:assert/strict'

const [base, mode, kind, project] = process.argv.slice(2)
const branch = mode === 'source' ? 'src' : 'lib/types'
const suffix = mode === 'source' ? 'ts' : 'js'
process.env.SYNLOVE_PLUGINS_BASE_URL = base
process.env.SYNLOVE_PLUGINS_API_KEY = 'fixture'
const real_fetch = globalThis.fetch
globalThis.fetch = (url, options) => {
  if (!String(url).startsWith(base + '/')) throw new Error('fixture blocked external request')
  return real_fetch(url, options)
}
const { MemoryRemoteClient } = await import(
  `../backend/packages/webhook/webhook-weixin/${branch}/memory/memoryRemoteClient.${suffix}`)
const client = new MemoryRemoteClient()
const days = await client.list_days()
if (kind === 'pagination') {
  assert.equal(days.length, 101)
  assert.equal(days[0].date, '2020-01-01')
  assert.equal(days.at(-1).date, '2020-04-10')
  assert.equal((await client.stats()).entries, 101)
  console.log(JSON.stringify({ ok: true, mode }))
} else {
assert.equal(days.length, mode === 'source' ? 101 : 102)
assert.equal(days[0].date, mode === 'source' ? '2020-01-01' : '1970-01-01')
assert.equal(days.at(-1).date, '2020-04-10')
const entry = { id: `plugin-${mode}`, ts: 1000, role: 'user', text: '插件记忆闭环' }
assert.equal(await client.append(entry), true)
assert.equal(await client.append(entry), false)
assert.equal((await client.read_day('1970-01-01')).entries.find(item => item.id === entry.id).text, entry.text)
assert.equal((await client.memory_statistics()).timeline.entries, mode === 'source' ? 102 : 103)
if (project) {
  const { DashboardStore } = await import('../console/dashboard/DashboardStore.mjs')
  const dashboard = new DashboardStore({ project })
  dashboard.set_directory({ services: { plugins: { baseURL: base, management: 'external' } } })
  assert.equal((await dashboard.read_snapshot('memory')).data.timeline_days, 102)
}
assert.equal((await client.search('插件记忆闭环')).length, mode === 'source' ? 1 : 2)
await assert.rejects(() => client.append({ ...entry, role: 'invalid' }))
const wrong = new MemoryRemoteClient({ api_key: 'wrong' })
await assert.rejects(() => wrong.list_days(), /HTTP 401/)
console.log(JSON.stringify({ ok: true, mode }))
}
