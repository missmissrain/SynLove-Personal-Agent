/**
 * 功能：通过记忆插件公共 MCP 读写主动研究记事簿。
 * 实现：只传固定操作与 JSON 参数，不打开本地数据目录或保存第二份状态。
 * 注册参数：可注入 ServiceRpcClient；默认由统一服务目录解析插件地址与凭据。
 */
import { ServiceRpcClient } from '../../../../../../kernel/transport/ServiceRpcClient.ts'
import { service_config } from '../../../../../../kernel/registry/ServiceCatalog.ts'

/** 记事簿条目。 */
export interface NotebookEntry {
  readonly id: string
  readonly topic_id: string
  readonly kind: string
  readonly title: string
  readonly summary: string
  readonly sources: readonly string[]
  readonly created_at: number
  readonly fresh_hours: number
  readonly mentioned_at?: number
}

/** 提醒状态。 */
export interface NotebookState {
  readonly version: number
  readonly next_nudge_at?: number
  readonly last_nudge_at?: number
}

/** 记忆插件记事簿客户端。 */
export class NotebookClient {
  private readonly rpc: ServiceRpcClient

  constructor(rpc?: ServiceRpcClient) {
    /** rpc 为可选插件传输替身；默认读取统一服务目录。 */
    this.rpc = rpc ?? new ServiceRpcClient(service_config('plugins'), 'plugins')
  }

  /** operation/params 为固定记事簿动作及参数；返回插件结构化回执。 */
  private async call(operation: string, params: Record<string, unknown> = {}): Promise<Record<string, unknown>> {
    return await this.rpc.call('notebook_call', { operation, params })
  }

  /** 无参数；读取全部条目供主动研究去重。 */
  async entries(): Promise<NotebookEntry[]> {
    return (await this.call('notebook_entries')).entries as NotebookEntry[]
  }

  /** input 为新条目；请求记忆插件持久追加并返回条目。 */
  async append(input: Omit<NotebookEntry, 'id' | 'mentioned_at' | 'created_at'> & { created_at?: number }): Promise<NotebookEntry> {
    return (await this.call('notebook_append', { ...input })).entry as NotebookEntry
  }

  /** id 为稳定条目编号；返回条目或 undefined。 */
  async get(id: string): Promise<NotebookEntry | undefined> {
    return ((await this.call('notebook_get', { id })).entry as NotebookEntry | null) ?? undefined
  }

  /** days/now/limit 为时间窗、当前毫秒及数量；按新到旧读取。 */
  async recent(days: number, now: number, limit = 8): Promise<NotebookEntry[]> {
    return (await this.call('notebook_recent', { days, now, limit })).entries as NotebookEntry[]
  }

  /** query/now/limit 为关键词、当前毫秒及数量；返回匹配条目。 */
  async search(query: string, now: number, limit = 8): Promise<NotebookEntry[]> {
    return (await this.call('notebook_search', { query, now, limit })).entries as NotebookEntry[]
  }

  /** days/now 为时间窗与当前毫秒；返回未提及条目。 */
  async unread(days: number, now: number): Promise<NotebookEntry[]> {
    return (await this.call('notebook_unread', { days, now })).entries as NotebookEntry[]
  }

  /** ids/at 为已播条目编号及时间；由记忆插件原子标记。 */
  async mark_mentioned(ids: readonly string[], at: number): Promise<void> {
    await this.call('notebook_mark_mentioned', { ids: [...ids], now: at })
  }

  /** 无参数；读取记忆插件提醒水位。 */
  async state(): Promise<NotebookState> {
    return await this.call('notebook_state') as unknown as NotebookState
  }

  /** patch 为提醒水位；由记忆插件原子写入。 */
  async set_state(patch: Partial<NotebookState>): Promise<void> {
    await this.call('notebook_set_state', { patch })
  }

  /** entry/now 为条目和当前时间；判断内容是否仍新鲜。 */
  static fresh(entry: NotebookEntry, now: number): boolean {
    return now - entry.created_at <= entry.fresh_hours * 3_600_000
  }

  /** entry/now 为条目和当前时间；返回已过去的小时数。 */
  static age_hours(entry: NotebookEntry, now: number): number {
    return Math.max(0, Math.round((now - entry.created_at) / 3_600_000))
  }
}

/** 进程内共享传输客户端，不保存记事簿状态。 */
let shared_instance: NotebookClient | undefined
export function shared_notebook(): NotebookClient {
  shared_instance ??= new NotebookClient()
  return shared_instance
}
