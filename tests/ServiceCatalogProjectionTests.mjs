/** 功能：验证控制台端点投影只读取 ServiceCatalog 登记。
 * 实现：临时 serviceConfig.json 覆盖端口，检查环境覆盖与缺失登记失败。
 * 注册参数：无。测试不启动控制台或业务服务。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import { mkdtemp, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { ServiceCatalogProjection } from '../console/ServiceCatalogProjection.mjs'

test('控制台端点读取目录登记', async () => {
  const root = await mkdtemp(join(tmpdir(), 'synlove-catalog-'))
  const config = join(root, 'serviceConfig.json')
  await writeFile(config, JSON.stringify({ version: 1, services: {
    core: { webURL: 'http://127.0.0.1:19080' },
    channels: { weixinAdminURL: 'http://127.0.0.1:19081' },
  } }), 'utf8')
  const catalog = new ServiceCatalogProjection(root, { SYNLOVE_SERVICE_CONFIG: config })
  assert.equal(catalog.url('core', 'webURL'), 'http://127.0.0.1:19080')
  assert.equal(catalog.url('channels', 'weixinAdminURL'), 'http://127.0.0.1:19081')
})

test('控制台端点允许显式环境覆盖', async () => {
  const root = await mkdtemp(join(tmpdir(), 'synlove-catalog-'))
  const config = join(root, 'serviceConfig.json')
  await writeFile(config, JSON.stringify({ version: 1, services: {
    core: { webURL: 'http://127.0.0.1:19080' },
  } }), 'utf8')
  const catalog = new ServiceCatalogProjection(root, {
    SYNLOVE_SERVICE_CONFIG: config, SYNLOVE_CORE_WEBURL: 'http://127.0.0.1:19090',
  })
  assert.equal(catalog.url('core', 'webURL'), 'http://127.0.0.1:19090')
})

test('控制台端点拒绝缺失目录登记', async () => {
  const root = await mkdtemp(join(tmpdir(), 'synlove-catalog-'))
  const config = join(root, 'serviceConfig.json')
  await writeFile(config, JSON.stringify({ version: 1, services: {} }), 'utf8')
  const catalog = new ServiceCatalogProjection(root, { SYNLOVE_SERVICE_CONFIG: config })
  assert.throws(() => catalog.url('core', 'webURL'), /core\.webURL/)
})
