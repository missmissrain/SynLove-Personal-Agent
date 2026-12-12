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
} from './timelineTypes.ts'
import type {
  GraphPath,
  GraphSnapshot,
  PersonNode,
  RelationEdge,
} from './graphTypes.ts'

import { ServiceRpcClient } from '../../../../../../kernel/transport/ServiceRpcClient.ts'
import { service_config } from '../../../../../../kernel/registry/ServiceCatalog.ts'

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

  /** days 为 1 至 90 天；full_scan 表示完整重扫；请求由记忆插件持久化。 */
  async request_graph_backfill(days = 30, full_scan = false): Promise<{ id: string; days: number; fullScan: boolean }> {
    return await this.rpc.admin('graph-backfill-request', { days, fullScan: full_scan }) as unknown as
      { id: string; days: number; fullScan: boolean }
  }

  /** 无参数；读取记忆插件持有的待处理回溯请求。 */
  async graph_backfill_status(): Promise<{ id: string; days: number; fullScan: boolean } | null> {
    const result = await this.rpc.admin('graph-backfill-status')
    return result.request as { id: string; days: number; fullScan: boolean } | null
  }

  /** id 为已完成的回溯请求；只确认同一请求，新的请求保持待处理。 */
  async acknowledge_graph_backfill(id: string): Promise<boolean> {
    const result = await this.rpc.admin('graph-backfill-ack', { id })
    return result.acknowledged === true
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
    return this.find_in_snapshot(await this.snapshot(), name_or_id)
  }

  /** snapshot为单次远程快照，name_or_id为姓名/别名/ID；同一查询不重复读取可能变化的图谱。 */
  private find_in_snapshot(snapshot: GraphSnapshot, name_or_id: string): PersonNode | undefined {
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

  /** from_name/to_name为关系两端，max_depth限制1至8跳；按原图谱契约返回有向无环简单路径。 */
  async paths(from_name: string, to_name: string, options: { max_depth?: number } = {}): Promise<GraphPath[]> {
    const snapshot = await this.snapshot()
    const start = this.find_in_snapshot(snapshot, from_name)
    const end = this.find_in_snapshot(snapshot, to_name)
    if (start === undefined || end === undefined) return []
    const max_depth = Math.max(1, Math.min(8, options.max_depth ?? 4))
    const nodes = new Map(snapshot.nodes.map(node => [node.id, node]))
    const outgoing = new Map<string, RelationEdge[]>()
    for (const edge of snapshot.edges) outgoing.set(edge.from, [...outgoing.get(edge.from) ?? [], edge])
    const results: GraphPath[] = []
    const name = (id: string): string => nodes.get(id)?.name ?? id
    // current为当前节点，visited随本条路径去重，hops为已走关系；保留原深度限制与短路径优先。
    const walk = (current: string, visited: Set<string>, hops: RelationEdge[]): void => {
      if (hops.length >= max_depth) return
      for (const edge of outgoing.get(current) ?? []) {
        if (visited.has(edge.to)) continue
        const next = [...hops, edge]
        if (edge.to === end.id) {
          const node_ids = [start.id, ...next.map(item => item.to)]
          results.push({ node_ids, names: node_ids.map(name),
            hops: next.map(item => ({ from: name(item.from), to: name(item.to), label: item.label })),
            readable: next.map(item => `${name(item.from)}的${item.label}是${name(item.to)}`).join('，') })
        } else {
          visited.add(edge.to)
          walk(edge.to, visited, next)
          visited.delete(edge.to)
        }
      }
    }
    walk(start.id, new Set([start.id]), [])
    return results.sort((left, right) => left.hops.length - right.hops.length)
  }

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
