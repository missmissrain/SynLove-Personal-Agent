/** 功能：验证Harness远程记忆客户端的失败传播、重复写保护与分页协议，不创建本地记忆仓储。 */
import test from 'node:test'
import assert from 'node:assert/strict'
import { MemoryRemoteClient } from '../backend/packages/webhook/webhook-weixin/lib/types/memory/memoryRemoteClient.js'

test('远程图谱查询支持别名、关系方向、深度及环，单次查询使用同一快照', async () => {
  const graph = new MemoryRemoteClient({ base_url: 'http://memory.fixture/v1', api_key: 'fixture' })
  let snapshots = 0
  graph['rpc'] = { call: async name => {
    assert.equal(name, 'graph_snapshot')
    snapshots += 1
    return { nodes: [{ id: 'a', name: '欣爱', aliases: ['助手'] }, { id: 'b', name: '主人' },
      { id: 'c', name: '小林' }], edges: [
      { from: 'a', to: 'b', label: '主人' }, { from: 'b', to: 'c', label: '同事' },
      { from: 'a', to: 'c', label: '朋友' }, { from: 'b', to: 'a', label: '助手' },
    ] }
  } }
  const paths = await graph.paths(' 助手 ', '小林')
  assert.equal(snapshots, 1)
  assert.deepEqual(paths.map(path => path.names), [['欣爱', '小林'], ['欣爱', '主人', '小林']])
  assert.equal(paths[1].readable, '欣爱的主人是主人，主人的同事是小林')
  assert.deepEqual(await graph.neighborhood('助手', { max_depth: 1 }), [
    { name: '主人', label: '主人', depth: 1 }, { name: '小林', label: '朋友', depth: 1 },
  ])
  assert.equal(snapshots, 2)
  assert.equal((await graph.paths('欣爱', '小林', { max_depth: 1 })).length, 1)
  assert.deepEqual(await graph.paths('未知的人', '小林'), [])
  assert.deepEqual(await graph.neighborhood('未知的人'), [])
})

test('远端失败不回退本地、重复追加只提交一次语义', async () => {
  const calls = []
  const client = new MemoryRemoteClient({ base_url: 'http://memory.fixture/v1', api_key: 'fixture' })
  client['rpc'] = { call: async (name, args) => {
    calls.push({ name, args })
    if (name === 'memory_append') return { written: args.entry.id === 'first' }
    if (name === 'memory_days') return { days: [{ date: '2020-01-01', entries: 1, user_entries: 1, assistant_entries: 0, last_ts: 1 }] }
    if (name === 'memory_read') return { date: '2020-01-01', entries: [{ id: 'first', ts: 1, role: 'user', text: 'fixture' }], meta: { updated_at: 1 } }
    throw new Error('服务不可用')
  } }
  assert.equal(await client.append({ id: 'first', ts: 1, role: 'user', text: 'fixture' }), true)
  assert.equal(await client.append({ id: 'replay', ts: 1, role: 'user', text: 'fixture' }), false)
  assert.deepEqual((await client.read_day('2020-01-01')).entries[0].id, 'first')
  await assert.rejects(() => client.update_summary('2020-01-01', '摘要'), /服务不可用/)
  assert.deepEqual(calls.map(item => item.name), ['memory_append', 'memory_append', 'memory_read', 'memory_update_summary'])
})

test('远程日期查询保留分页游标和服务端过滤参数', async () => {
  const client = new MemoryRemoteClient({ base_url: 'http://memory.fixture/v1', api_key: 'fixture' })
  let page = 0
  client['rpc'] = { call: async (name, args) => {
    assert.equal(name, 'memory_days')
    page += 1
    return page === 1
      ? { days: Array.from({ length: 100 }, (_, index) => ({ date: `2020-01-${String(index + 1).padStart(2, '0')}`, entries: 1, user_entries: 1, assistant_entries: 0 })) }
      : { days: [{ date: '2019-12-31', entries: 1, user_entries: 1, assistant_entries: 0 }] }
  } }
  const days = await client.list_days()
  assert.equal(days.length, 101)
  assert.equal(days[0].date, '2019-12-31')
  assert.equal(days.at(-1).date, '2020-01-99')
})
