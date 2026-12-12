/** 功能：验证控制台 DashboardStore 只使用服务目录中的 Facts 地址。
 * 实现：临时配置覆盖 Facts 地址并检查缺失登记时的显式失败。
 * 注册参数：无。测试不访问网络服务。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import { mkdtemp, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DashboardStore } from '../console/dashboard/DashboardStore.mjs'

test('DashboardStore 使用目录 Facts 地址', async () => {
  const root = await mkdtemp(join(tmpdir(), 'synlove-dashboard-'))
  const config = join(root, 'serviceConfig.json')
  await writeFile(config, JSON.stringify({ version: 1, services: {
    facts: { baseURL: 'http://127.0.0.1:19082/v1', management: 'external' },
  } }), 'utf8')
  const store = new DashboardStore({ project: root, env: { SYNLOVE_SERVICE_CONFIG: config } })
  store.set_directory({ services: { facts: { baseURL: 'http://127.0.0.1:19082/v1', management: 'external' } } })
  assert.equal(store.endpoint('facts').cfg.baseURL, 'http://127.0.0.1:19082/v1')
})

test('DashboardStore 拒绝缺失 Facts 地址', async () => {
  const root = await mkdtemp(join(tmpdir(), 'synlove-dashboard-'))
  const config = join(root, 'serviceConfig.json')
  await writeFile(config, JSON.stringify({ version: 1, services: {} }), 'utf8')
  const store = new DashboardStore({ project: root, env: { SYNLOVE_SERVICE_CONFIG: config } })
  store.set_directory({ services: {} })
  assert.throws(() => store.endpoint('facts'), /facts\.baseURL/)
})

test('DashboardStore 启动后只使用 Core 服务目录投影', () => {
  const store = new DashboardStore({ project: 'unavailable-project', env: {
    SYNLOVE_FACTS_BASE_URL: 'http://127.0.0.1:19083/v1',
  } })
  store.set_directory({ services: { facts: {
    baseURL: 'http://127.0.0.1:19082/v1', management: 'external',
  } } })
  assert.equal(store.endpoint('facts').cfg.baseURL, 'http://127.0.0.1:19083/v1')
  assert.throws(() => store.endpoint('plugins'), /plugins\.baseURL/)
})
