/** 功能：验证 TypeScript 远程客户端统一读取公共服务登记。
 * 实现：Node 24 原生 strip-types 导入源码，不访问网络或业务数据库。
 * 注册参数：无。
 */
import assert from 'node:assert/strict'

const { service_config } = await import('../../../../kernel/registry/ServiceCatalog.ts')

const saved = process.env.SYNLOVE_STATE_BASE_URL
delete process.env.SYNLOVE_STATE_BASE_URL
assert.throws(() => service_config('state'), /缺少服务目录注入地址/)
process.env.SYNLOVE_STATE_BASE_URL = 'http://127.0.0.1:32123/v1'
assert.equal(service_config('state').base_url, process.env.SYNLOVE_STATE_BASE_URL)
if (saved === undefined) delete process.env.SYNLOVE_STATE_BASE_URL
else process.env.SYNLOVE_STATE_BASE_URL = saved

const custom = service_config('qqstate', {
  base_url: 'http://example.test/qqstate/v1/', api_key: 'fixture', timeout_ms: 1234,
})
assert.deepEqual(custom, {
  base_url: 'http://example.test/qqstate/v1', api_key: 'fixture', timeout_ms: 1234,
})

assert.throws(() => service_config('unknown'), /未知服务登记/)
for (const base_url of ['file:///tmp/state', 'http://user:secret@example.test/v1', 'http://example.test/v1?token=x']) {
  assert.throws(() => service_config('state', { base_url }), /服务地址无效/)
}
console.log('typescript-service-catalog-ok')
