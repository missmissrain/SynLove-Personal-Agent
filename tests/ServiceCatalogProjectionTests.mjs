/** 功能：验证控制台引导地址只由启动器注入，并在 Core 就绪后使用 HTTP 目录。
 * 实现：使用隔离环境对象和 Core 目录回执，不访问项目配置文件。
 * 注册参数：无；测试不启动真实服务。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import { ServiceCatalogProjection } from '../console/ServiceCatalogProjection.mjs'

test('控制台仅接受显式注入的 Core 引导地址', () => {
  const catalog = new ServiceCatalogProjection('unavailable-project', {
    SYNLOVE_CORE_BASE_URL: 'http://127.0.0.1:19080/v1',
    SYNLOVE_CORE_WEBURL: 'http://127.0.0.1:19081',
  })
  assert.equal(catalog.url('core', 'baseURL'), 'http://127.0.0.1:19080/v1')
  assert.equal(catalog.url('core', 'webURL'), 'http://127.0.0.1:19081')
  assert.throws(() => catalog.url('channels', 'weixinAdminURL'), /未在 ServiceCatalog 登记/)
})

test('控制台拒绝缺失引导地址', () => {
  assert.throws(() => new ServiceCatalogProjection('unavailable-project', {}),
    /Core 引导地址未由启动器注入/)
})

test('Core HTTP 目录覆盖引导快照且拒绝错误身份', () => {
  const catalog = new ServiceCatalogProjection('unavailable-project', {
    SYNLOVE_CORE_BASE_URL: 'http://127.0.0.1:19080/v1',
    SYNLOVE_CORE_WEBURL: 'http://127.0.0.1:19081',
  })
  catalog.update({ ok: true, service: 'core', protocol: 1, services: {
    core: { baseURL: 'http://127.0.0.1:19090/v1', webURL: 'http://127.0.0.1:19091' },
    channels: { weixinAdminURL: 'http://127.0.0.1:19092' },
  } })
  assert.equal(catalog.url('core', 'webURL'), 'http://127.0.0.1:19091')
  assert.equal(catalog.url('channels', 'weixinAdminURL'), 'http://127.0.0.1:19092')
  assert.throws(() => catalog.update({ ok: true, service: 'facts', protocol: 1, services: {} }), /协议无效/)
  assert.equal(catalog.url('core', 'webURL'), 'http://127.0.0.1:19091')
})
