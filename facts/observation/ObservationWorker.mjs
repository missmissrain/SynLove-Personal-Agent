/**
 * Facts 的观测工作进程。通过标准输入输出接收固定查询，复用评分库和同步缓存。
 * 参数为项目根目录，后台每 15 秒同步观测。
 */
import { once } from 'node:events'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { ObservationStore } from './ObservationStore.mjs'
import { ModelCatalogClient } from './ModelCatalogClient.mjs'
import { read_log } from './LogTail.mjs'
import { read_usage } from './UsageSummary.mjs'
import { RelayTrust } from '../../kernel/transport/RelayTrust.mjs'

const root = process.argv[2]
const config = join(root, 'config')
const models = new ModelCatalogClient()
RelayTrust.configure_trust(root)

/** name 为 Facts 私有观测凭据环境名；只从启动器注入的环境读取。 */
function secret(name) {
  return process.env[name] || ''
}

const store = new ObservationStore({ runtime: join(root, 'runtime'), config, secret,
  catalog: models, events: process.argv[3] })
const sync = setInterval(() => void store.sync_remote().catch(() => {}), 15000)
sync.unref()

try {
  for await (const line of createInterface({ input: process.stdin, crlfDelay: Infinity })) {
    let result
    try {
      const { action, args } = JSON.parse(line)
      if (action === 'list' || action === 'trends') await store.sync_remote()
      const operations = { list: () => store.list(args), trends: () => store.trends(args.days),
        detail: () => store.detail(args.traceId), score: () => store.set_score(args), logs: () => read_log(store.runtime, args.name, args.lines),
        usage: async () => read_usage(store.runtime, await models.read_catalog(), args.days) }
      if (!Object.hasOwn(operations, action)) throw new Error('观测操作未知')
      result = { value: await operations[action]() }
    } catch (error) {
      result = error instanceof RangeError
        ? { invalid: error.message }
        : { unavailable: true }
    }
    if (!process.stdout.write(JSON.stringify(result) + '\n')) await once(process.stdout, 'drain')
  }
} finally {
  clearInterval(sync)
  await store.syncing
  store.close()
}
