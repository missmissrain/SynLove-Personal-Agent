/** 功能：验证控制台 Core 代理只使用 ServiceCatalog 登记的地址。
 * 实现：用临时 serviceConfig.json 检查自定义地址和缺失登记的显式失败。
 * 注册参数：无。测试不启动网络服务，不修改真实配置。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import { mkdtemp, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { ServiceProxy } from '../console/ServiceProxy.mjs'

test('控制台 Core 代理读取目录地址', async () => {
  const root = await mkdtemp(join(tmpdir(), 'synlove-console-'))
  const config = join(root, 'serviceConfig.json')
  await writeFile(config, JSON.stringify({ version: 1, services: {
    core: { baseURL: 'http://127.0.0.1:19090/v1', management: 'external', timeoutSeconds: 9 },
  } }), 'utf8')
  const proxy = new ServiceProxy(root, { SYNLOVE_SERVICE_CONFIG: config })
  assert.equal(proxy.url, 'http://127.0.0.1:19090/v1')
  assert.equal(proxy.timeout, 9000)
})

test('控制台 Core 代理拒绝缺失目录地址', async () => {
  const root = await mkdtemp(join(tmpdir(), 'synlove-console-'))
  const config = join(root, 'serviceConfig.json')
  await writeFile(config, JSON.stringify({ version: 1, services: { core: { management: 'external' } } }), 'utf8')
  assert.throws(() => new ServiceProxy(root, { SYNLOVE_SERVICE_CONFIG: config }), /core\.baseURL/)
})
