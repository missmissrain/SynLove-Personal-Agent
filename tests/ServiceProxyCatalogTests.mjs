/** 功能：验证控制台 Core 代理只使用注入引导与 Core 目录投影。
 * 实现：使用隔离环境与目录回执检查自定义地址及缺失登记。
 * 注册参数：无；测试不启动网络服务。
 */
import assert from 'node:assert/strict'
import test from 'node:test'
import { ServiceProxy } from '../console/ServiceProxy.mjs'
import { ServiceCatalogProjection } from '../console/ServiceCatalogProjection.mjs'

test('控制台 Core 代理读取目录地址', () => {
  const env = { SYNLOVE_CORE_BASE_URL: 'http://127.0.0.1:19090/v1',
    SYNLOVE_CORE_WEBURL: 'http://127.0.0.1:19091' }
  const projection = new ServiceCatalogProjection('unavailable-project', env)
  projection.update({ ok: true, service: 'core', protocol: 1, services: {
    core: { baseURL: 'http://127.0.0.1:19090/v1', management: 'external', timeoutSeconds: 9 },
  } })
  const proxy = new ServiceProxy('unavailable-project', env, projection)
  assert.equal(proxy.url, 'http://127.0.0.1:19090/v1')
  assert.equal(proxy.timeout, 9000)
})

test('控制台 Core 代理拒绝缺失目录地址', () => {
  const env = { SYNLOVE_CORE_BASE_URL: 'http://127.0.0.1:19090/v1',
    SYNLOVE_CORE_WEBURL: 'http://127.0.0.1:19091' }
  const projection = new ServiceCatalogProjection('unavailable-project', env)
  projection.update({ ok: true, service: 'core', protocol: 1, services: {
    core: { management: 'external' },
  } })
  delete env.SYNLOVE_CORE_BASE_URL
  assert.throws(() => new ServiceProxy('unavailable-project', env, projection), /core\.baseURL/)
})

test('控制台 Core 代理复用引导投影，不读取项目配置文件', () => {
  const proxy = new ServiceProxy('unavailable-project', {}, {
    service(name) {
      assert.equal(name, 'core')
      return { baseURL: 'http://127.0.0.1:19090/v1', management: 'managed' }
    },
  })
  assert.equal(proxy.url, 'http://127.0.0.1:19090/v1')
})
