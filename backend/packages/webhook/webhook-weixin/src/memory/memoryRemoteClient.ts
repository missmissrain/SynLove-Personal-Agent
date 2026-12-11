/**
 * 长期记忆远程端口。参数为统一插件服务地址、鉴权环境变量和请求超时。
 *
 * 该类只负责异步 HTTP 调用与轻量查询投影，不持有时间线或图谱副本，不访问本地记忆目录。
 * `SYNLOVE_PLUGINS_BASE_URL` 可指向本机或远程服务；密钥只从 `SYNLOVE_PLUGINS_API_KEY`
 * 读取。网络失败直接抛错，调用方不得回退到另一份本地数据库。
 */
import type {
  TimelineDay,
  TimelineDayMeta,
  TimelineEntry,
  TimelineReadFilter,
  TimelineSearchHit,
  TimelineSummarizer,
} from './timelineTypes.ts'
import type {
  GraphPath,
  GraphSnapshot,
  PersonNode,
  RelationEdge,
} from './graphTypes.ts'

import { ServiceRpcClient } from '../../../../../../kernel/transport/ServiceRpcClient.ts'
import { service_config } from '../../../../../../kernel/registry/ServiceCatalog.ts'
import { probe } from '../diagnostics/probe.ts'

type Json = Record<string, unknown>

/** 远程记忆客户端。 */
export class MemoryRemoteClient {
  private readonly rpc: ServiceRpcClient

  constructor(options: {
    base_url?: string
    api_key?: string
    timeout_ms?: number
  } = {}) {
    this.rpc = new ServiceRpcClient(service_config('plugins', options), 'plugins')
  }

  /** 无参数；统计由记忆所属服务计算，不在Harness遍历数据目录。 */
  async memory_statistics(): Promise<{
    timeline: { days: number; entries: number; bytes: number; dir: string }
    graph: { people: number; relations: number; bytes: number; dir: string }
  }> {
    return await this.rpc.admin('stats') as unknown as Awaited<ReturnType<MemoryRemoteClient['memory_statistics']>>
  }

  /** target为timeline或graph；仅显式管理操作调用，模型工具不注册该能力。 */
  async clear_memory(target: 'timeline' | 'graph'): Promise<{ target: string; files: number; bytes: number; dir: string }> {
    return await this.rpc.admin('clear', { target }) as unknown as { target: string; files: number; bytes: number; dir: string }
  }

  /** 追加一条时间线记录；返回是否真的写入。 */
  async append(entry: TimelineEntry): Promise<boolean> {
    const result = await this.rpc.call('memory_append', { entry })
    return result.written === true
  }

  /** 按服务约定时区把时间戳转换为日期键。 */
  day_key(ts: number): string {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
    }).format(new Date(ts))
  }

  /** 逐页读取全部日期索引，并恢复本地仓储约定的日期升序。 */
  async list_days(): Promise<TimelineDayMeta[]> {
    const days: TimelineDayMeta[] = []
    const seen = new Set<string>()
    for (let offset = 0; ; offset += 100) {
      const result = await this.rpc.call('memory_days', { limit: 100, offset })
      if (!Array.isArray(result.days)) throw new Error('memory 日期索引协议无效')
      const page = result.days as TimelineDayMeta[]
      if (page.some(day => seen.has(day.date))) throw new Error('memory 日期分页未前进')
      for (const day of page) seen.add(day.date)
      days.push(...page)
      if (page.length < 100) return days.sort((left, right) => left.date.localeCompare(right.date))
    }
  }

  /** 读取某日摘要。 */
  async read_summary(date: string): Promise<string | undefined> {
    const result = await this.rpc.call('memory_read', { date, includeEntries: false })
    return typeof result.summary === 'string' && result.summary !== '' ? result.summary : undefined
  }

  /** 读取某一天的完整时间线。 */
  async read_day(date: string, filter?: TimelineReadFilter): Promise<TimelineDay> {
    const day = await this.rpc.call('memory_read', { date, includeEntries: true }) as Json
    let entries = Array.isArray(day.entries) ? day.entries as TimelineEntry[] : []
    if (filter?.user_id !== undefined) entries = entries.filter(item => item.user_id === filter.user_id)
    if (filter?.session_id !== undefined) entries = entries.filter(item => item.session_id === filter.session_id)
    const summary = typeof day.summary === 'string' && day.summary !== '' ? day.summary : undefined
    return {
      ...summary === undefined ? {} : { summary },
      entries,
      meta: {
        date: String(day.date ?? date),
        timezone: 'Asia/Shanghai',
        entries: entries.length,
        user_entries: entries.filter(item => item.role === 'user').length,
        assistant_entries: entries.filter(item => item.role === 'assistant').length,
        updated_at: Number((day.meta as Json).updated_at),
        ...entries.length === 0 ? {} : {
          first_ts: Math.min(...entries.map(item => item.ts)),
          last_ts: Math.max(...entries.map(item => item.ts)),
        },
        ...(day.meta as Json).summary_updated_at === undefined ? {} : {
          summary_updated_at: Number((day.meta as Json).summary_updated_at),
        },
      },
    }
  }

  /** 按日期和稳定 ID 更新记录字段。 */
  async update_entry(date: string, entry_id: string, patch: Json): Promise<boolean> {
    const result = await this.rpc.call('memory_update_entry', { date, entryId: entry_id, patch })
    return result.updated === true
  }

  /** 更新媒体附件的描述。 */
  async update_attachment_description(
    date: string,
    entry_id: string,
    attachment_id: string,
    description: string,
  ): Promise<boolean> {
    const result = await this.rpc.call('memory_update_attachment', {
      date, entryId: entry_id, attachmentId: attachment_id, description,
    })
    return result.updated === true
  }

  /** 更新某日摘要。 */
  async update_summary(date: string, summary: string, meta?: Json): Promise<boolean> {
    const result = await this.rpc.call('memory_update_summary', { date, summary, ...meta === undefined ? {} : { meta } })
    return result.updated === true
  }

  /** 返回已达到空闲阈值、且尚未生成摘要的日期。 */
  async days_needing_summary(now = Date.now()): Promise<string[]> {
    const dates = await this.list_days()
    const failures = (await this.rpc.admin('summary-state')).failures as Record<string, number>
    const due: string[] = []
    const idle_ms = Math.max(1, Number(process.env.DSH_TIMELINE_IDLE_HOURS ?? '3')) * 3_600_000
    for (const item of dates) {
      if ((failures[item.date] ?? 0) >= 3) continue
      if (item.last_ts === undefined || now - item.last_ts < idle_ms) continue
      if ((item.summary_updated_at ?? 0) < item.last_ts) due.push(item.date)
    }
    return due
  }

  /** 调用注入的摘要器并把结果提交给远程记忆服务。 */
  async summarize_due(summarizer: TimelineSummarizer, now = Date.now()): Promise<string[]> {
    const updated: string[] = []
    for (const date of await this.days_needing_summary(now)) {
      try {
        const day = await this.read_day(date)
        const result = await summarizer({ date, timezone: 'Asia/Shanghai', entries: day.entries,
          ...day.summary === undefined ? {} : { previous_summary: day.summary } })
        if (!result.text.trim()) throw new Error('摘要正文为空')
        if (await this.update_summary(date, result.text, { model: result.model ?? '' })) updated.push(date)
      } catch (error) {
        await this.rpc.admin('summary-state', { date, failed: true })
        probe('timeline', 'summary.failed', { date, errorType: error instanceof Error ? error.name : 'unknown' })
      }
    }
    return updated
  }

  /** 读取时间线统计。 */
  async stats(): Promise<{ days: number, entries: number, first_date?: string, last_date?: string }> {
    const days = await this.list_days()
    const result: { days: number, entries: number, first_date?: string, last_date?: string } = {
      days: days.length,
      entries: days.reduce((sum, day) => sum + day.entries, 0),
    }
    if (days.length > 0) {
      const first = days[0]?.date
      const last = days[days.length - 1]?.date
      if (first !== undefined) result.first_date = first
      if (last !== undefined) result.last_date = last
    }
    return result
  }

  /** 按关键词搜索时间线。 */
  async search(keyword: string, options: {
    limit?: number
    from?: string
    to?: string
    user_id?: string
    session_id?: string
  } = {}): Promise<TimelineSearchHit[]> {
    const result = await this.rpc.call('memory_search', { keyword, limit: options.limit ?? 20,
      ...options.from === undefined ? {} : { from: options.from },
      ...options.to === undefined ? {} : { to: options.to },
      ...options.user_id === undefined ? {} : { userId: options.user_id },
      ...options.session_id === undefined ? {} : { sessionId: options.session_id } })
    const hits = Array.isArray(result.hits) ? result.hits as Array<{ date: string, entry: TimelineEntry }> : []
    return hits
      .filter(hit => options.from === undefined || hit.date >= options.from)
      .filter(hit => options.to === undefined || hit.date <= options.to)
  }

  /** 读取一个日期或日期区间。 */
  async read_range(from: string, to?: string, filter?: TimelineReadFilter): Promise<TimelineDay[]> {
    const end = to ?? from
    const days = await this.list_days()
    const selected = days
      .map(item => item.date)
      .filter(date => date >= from && date <= end)
    const result: TimelineDay[] = []
    for (const date of selected) {
      result.push(await this.read_day(date, filter))
    }
    return result
  }

  /** 读取图谱快照。 */
  async snapshot(): Promise<GraphSnapshot> {
    const result = await this.rpc.call('graph_snapshot')
    return {
      nodes: Array.isArray(result.nodes) ? result.nodes as PersonNode[] : [],
      edges: Array.isArray(result.edges) ? result.edges as RelationEdge[] : [],
    }
  }

  /** 确保图谱中心节点存在。 */
  async ensure_center(): Promise<void> {
    await this.rpc.call('graph_ensure_center')
  }

  /** 新增或更新人物节点。 */
  async upsert_person(person: Json): Promise<PersonNode> {
    const result = await this.rpc.call('graph_upsert_person', { person })
    return result.person as PersonNode
  }

  /** 新增或更新关系边。 */
  async upsert_edge(edge: Json): Promise<RelationEdge | undefined> {
    const result = await this.rpc.call('graph_upsert_edge', { edge })
    return result.edge as RelationEdge | undefined
  }

  /** 读取图谱增量水位。 */
  async last_update_ms(): Promise<number | undefined> {
    const result = await this.rpc.call('graph_watermark')
    return typeof result.ts === 'number' ? result.ts : undefined
  }

  /** 读取同一毫秒下已处理的记录 ID。 */
  async last_update_ids(): Promise<string[]> {
    const result = await this.rpc.call('graph_watermark')
    return Array.isArray(result.ids) ? result.ids.filter((id): id is string => typeof id === 'string') : []
  }

  /** 提交图谱增量水位。 */
  async set_last_update(ts: number, ids: readonly string[]): Promise<void> {
    await this.rpc.call('graph_watermark', { update: { ts, ids } })
  }

  /** 找到人物节点。 */
  async find(name_or_id: string): Promise<PersonNode | undefined> {
    const snapshot = await this.snapshot()
    const needle = name_or_id.trim().toLocaleLowerCase().replace(/\s+/g, '')
    return snapshot.nodes.find(node => node.id === name_or_id
      || node.name.toLocaleLowerCase().replace(/\s+/g, '') === needle
      || (node.aliases ?? []).some(alias => alias.toLocaleLowerCase().replace(/\s+/g, '') === needle))
  }

  /** 返回全部节点。 */
  async nodes(): Promise<PersonNode[]> { return [...(await this.snapshot()).nodes] }

  /** 返回从某节点出发的边。 */
  async edges_from(id: string): Promise<RelationEdge[]> {
    return (await this.snapshot()).edges.filter(edge => edge.from === id)
  }

  /** 返回指向某节点的边。 */
  async edges_to(id: string): Promise<RelationEdge[]> {
    return (await this.snapshot()).edges.filter(edge => edge.to === id)
  }

  /** 返回节点属性；年龄等派生字段由服务端存储值直接提供。 */
  async attributes(name: string): Promise<PersonNode | undefined> { return this.find(name) }

  /** 返回某人的关系网。 */
  async neighborhood(name: string, options: { max_depth?: number } = {}): Promise<Array<{ name: string, label: string, depth: number }>> {
    const snapshot = await this.snapshot()
    const start = await this.find_in_snapshot(snapshot, name)
    if (start === undefined) return []
    const max_depth = Math.max(1, Math.min(6, options.max_depth ?? 2))
    const nodes = new Map(snapshot.nodes.map(node => [node.id, node]))
    const outgoing = new Map<string, RelationEdge[]>()
    for (const edge of snapshot.edges) outgoing.set(edge.from, [...outgoing.get(edge.from) ?? [], edge])
    const seen = new Map<string, { name: string, label: string, depth: number }>()
    let frontier = [start.id]
    for (let depth = 1; depth <= max_depth; depth += 1) {
      const next: string[] = []
      for (const id of frontier) {
        for (const edge of outgoing.get(id) ?? []) {
          if (edge.to === start.id || seen.has(edge.to)) continue
          seen.set(edge.to, { name: nodes.get(edge.to)?.name ?? edge.to, label: edge.label, depth })
          next.push(edge.to)
        }
      }
      frontier = next
    }
    return [...seen.values()]
  }


}
