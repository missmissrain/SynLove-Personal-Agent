/** 功能：防止 TypeScript 远程客户端重新复制服务地址登记。
 * 实现：静态检查已迁移源码只调用 ServiceCatalog，不保留硬编码 URL fallback。
 * 注册参数：无。
 */
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

const files = [
  '../../core/synlove-core/src/memory/memoryRemoteClient.ts',
  '../../core/synlove-core/src/state/StateRemoteClient.ts',
  '../../../../channels/connectors/qq/QqStateRemoteClient.ts',
]
for (const file of files) {
  const source = await readFile(new URL(file, import.meta.url), 'utf8')
  assert.match(source, /ServiceCatalog\.ts/)
  assert.doesNotMatch(source, /\?\?\s*['"]http:\/\/127\.0\.0\.1:/)
}
console.log('typescript-service-catalog-usage-ok')
