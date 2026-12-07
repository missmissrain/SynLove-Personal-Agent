/**
 * Facts 的观测工作进程。通过标准输入输出接收固定查询，复用评分库和同步缓存。
 * 参数为项目根目录，后台每 15 秒同步观测。
 */
import { once } from 'node:events'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { ObservationStore } from './ObservationStore.mjs'
import { read_log } from './LogTail.mjs'
import { read_usage } from './UsageSummary.mjs'
import { RelayTrust } from '../../kernel/transport/RelayTrust.mjs'

const root = process.argv[2]
const config = join(root, 'config')
RelayTrust.configure_trust(root)

/** name 为配置文件名，缺少可选配置时返回空对象。 */
function read_config(name) {
  try {
    return JSON.parse(readFileSync(join(config, name), 'utf8').replace(/^\uFEFF/, ''))
  } catch {
    return {}
  }
}

/** name 为凭据环境变量，兼容原观测中继配置。 */
function secret(name) {
  if (process.env[name]) return process.env[name]
  const secrets = read_config('secrets.json')
  const providers = read_config('modelConfig.json').providers ?? {}
  const provider = Object.keys(providers).find(key => providers[key].apiKeyEnv === name)
  return provider === undefined ? secrets.relay?.token : secrets.providers?.[provider]?.apiKey
}

const store = new ObservationStore({ runtime: join(root, 'runtime'), config, secret, events: process.argv[3] })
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
        usage: () => read_usage(store.runtime, read_config("modelConfig.json"), args.days) }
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
