/** 事实服务 Token 用量汇总，沿用历史探针和模型定价配置。 */
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

/** 模型 id → 定价（从 providers 里找）。 */
function pricing_index(cfg) {
  const index = Object.create(null)
  for (const provider of Object.values(cfg.providers ?? {})) {
    for (const model of provider.models ?? []) {
      if (model.pricing) index[model.id] = model.pricing
    }
  }
  return index
}

/** runtime 为探针目录，cfg 为模型定价，days 为查询天数且默认 7 天。 */
export function read_usage(runtime, cfg, days) {
  const path = join(runtime, 'llm-probe.log')
  if (!existsSync(path)) return { days: [], total: {}, by_model: [] }
  const prices = pricing_index(cfg)
  const since = Date.now() - (days ?? 7) * 24 * 3600_000

  const by_day = Object.create(null)
  const by_model = Object.create(null)
  const total = { input: 0, output: 0, cacheRead: 0, totalTokens: 0, calls: 0, cost: 0 }

  for (const line of readFileSync(path, 'utf8').split('\n')) {
    if (line === '' || !line.includes('"usage"')) continue
    let d
    try { d = JSON.parse(line) } catch { continue }
    if (d.kind !== 'event' || d.type !== 'done' || d.usage === undefined) continue
    const at = Date.parse(d.at)
    if (Number.isFinite(at) && at < since) continue
    const date = (d.at ?? '').slice(0, 10)
    const usage = d.usage
    const price = prices[d.model]
    // 成本按定价表估算（元/M token）；没有定价就不算，避免编造。
    // 豆包是**按总输入长度分档**计价，所以支持 tiers：取"输入 token 落在哪一档"。
    let cost = 0
    if (price) {
      const tiers = Array.isArray(price.tiers) ? price.tiers : []
      const tier = tiers.find(item => (usage.input ?? 0) <= (item.maxInputTokens ?? Infinity)) ?? tiers.at(-1)
      const rate = tier ?? price
      cost = ((usage.input ?? 0) * (rate.input ?? 0)
        + (usage.cacheRead ?? 0) * (rate.cacheRead ?? rate.input ?? 0)
        + (usage.output ?? 0) * (rate.output ?? 0)) / 1_000_000
    }
    const day = by_day[date] ??= { date, input: 0, output: 0, cacheRead: 0, totalTokens: 0, calls: 0, cost: 0 }
    const model = by_model[d.model] ??= { model: d.model, input: 0, output: 0, cacheRead: 0, totalTokens: 0, calls: 0, cost: 0, priced: Boolean(price) }
    for (const target of [day, model, total]) {
      target.input += usage.input ?? 0
      target.output += usage.output ?? 0
      target.cacheRead += usage.cacheRead ?? 0
      target.totalTokens += usage.totalTokens ?? 0
      target.calls += 1
      target.cost += cost
    }
  }

  return {
    days: Object.values(by_day).sort((a, b) => a.date.localeCompare(b.date)),
    by_model: Object.values(by_model).sort((a, b) => b.totalTokens - a.totalTokens),
    total,
  }
}
