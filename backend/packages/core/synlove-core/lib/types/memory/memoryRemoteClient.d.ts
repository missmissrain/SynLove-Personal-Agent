/**
 * 长期记忆远程端口。参数为统一插件服务地址、鉴权环境变量和请求超时。
 *
 * 该类只负责异步 HTTP 调用与轻量查询投影，不持有时间线或图谱副本，不访问本地记忆目录。
 * `SYNLOVE_PLUGINS_BASE_URL` 可指向本机或远程服务；密钥只从 `SYNLOVE_PLUGINS_API_KEY`
 * 读取。网络失败直接抛错，调用方不得回退到另一份本地数据库。
 */
import type { TimelineDay, TimelineDayMeta, TimelineEntry, TimelineReadFilter, TimelineSearchHit } from './timelineTypes.ts';
import type { GraphPath, GraphSnapshot, PersonNode, RelationEdge } from './graphTypes.ts';
type Json = Record<string, unknown>;
/** 远程记忆客户端。 */
export declare class MemoryRemoteClient {
    private readonly rpc;
    constructor(options?: {
        base_url?: string;
        api_key?: string;
        timeout_ms?: number;
    });
    /** 无参数；统计由记忆所属服务计算，不在Harness遍历数据目录。 */
    memory_statistics(): Promise<{
        timeline: {
            days: number;
            entries: number;
            bytes: number;
            dir: string;
        };
        graph: {
            people: number;
            relations: number;
            bytes: number;
            dir: string;
        };
    }>;
    /** target为timeline或graph；仅显式管理操作调用，模型工具不注册该能力。 */
    clear_memory(target: 'timeline' | 'graph'): Promise<{
        target: string;
        files: number;
        bytes: number;
        dir: string;
    }>;
    /** days 为 1 至 90 天；full_scan 表示完整重扫；请求由记忆插件持久化。 */
    request_graph_backfill(days?: number, full_scan?: boolean): Promise<{
        id: string;
        days: number;
        fullScan: boolean;
    }>;
    /** 无参数；读取记忆插件持有的待处理回溯请求。 */
    graph_backfill_status(): Promise<{
        id: string;
        days: number;
        fullScan: boolean;
    } | null>;
    /** id 为已完成的回溯请求；只确认同一请求，新的请求保持待处理。 */
    acknowledge_graph_backfill(id: string): Promise<boolean>;
    /** 追加一条时间线记录；返回是否真的写入。 */
    append(entry: TimelineEntry): Promise<boolean>;
    /** 按服务约定时区把时间戳转换为日期键。 */
    day_key(ts: number): string;
    /** 逐页读取全部日期索引，并恢复本地仓储约定的日期升序。 */
    list_days(): Promise<TimelineDayMeta[]>;
    /** 读取某日摘要。 */
    read_summary(date: string): Promise<string | undefined>;
    /** 读取某一天的完整时间线。 */
    read_day(date: string, filter?: TimelineReadFilter): Promise<TimelineDay>;
    /** 按日期和稳定 ID 更新记录字段。 */
    update_entry(date: string, entry_id: string, patch: Json): Promise<boolean>;
    /** 更新媒体附件的描述。 */
    update_attachment_description(date: string, entry_id: string, attachment_id: string, description: string): Promise<boolean>;
    /** 更新某日摘要。 */
    update_summary(date: string, summary: string, meta?: Json): Promise<boolean>;
    /** 读取时间线统计。 */
    stats(): Promise<{
        days: number;
        entries: number;
        first_date?: string;
        last_date?: string;
    }>;
    /** 按关键词搜索时间线。 */
    search(keyword: string, options?: {
        limit?: number;
        from?: string;
        to?: string;
        user_id?: string;
        session_id?: string;
    }): Promise<TimelineSearchHit[]>;
    /** 读取一个日期或日期区间。 */
    read_range(from: string, to?: string, filter?: TimelineReadFilter): Promise<TimelineDay[]>;
    /** 读取图谱快照。 */
    snapshot(): Promise<GraphSnapshot>;
    /** 确保图谱中心节点存在。 */
    ensure_center(): Promise<void>;
    /** 新增或更新人物节点。 */
    upsert_person(person: Json): Promise<PersonNode>;
    /** 新增或更新关系边。 */
    upsert_edge(edge: Json): Promise<RelationEdge | undefined>;
    /** 读取图谱增量水位。 */
    last_update_ms(): Promise<number | undefined>;
    /** 读取同一毫秒下已处理的记录 ID。 */
    last_update_ids(): Promise<string[]>;
    /** 提交图谱增量水位。 */
    set_last_update(ts: number, ids: readonly string[]): Promise<void>;
    /** 找到人物节点。 */
    find(name_or_id: string): Promise<PersonNode | undefined>;
    /** snapshot为单次远程快照，name_or_id为姓名/别名/ID；同一查询不重复读取可能变化的图谱。 */
    private find_in_snapshot;
    /** 返回全部节点。 */
    nodes(): Promise<PersonNode[]>;
    /** 返回从某节点出发的边。 */
    edges_from(id: string): Promise<RelationEdge[]>;
    /** 返回指向某节点的边。 */
    edges_to(id: string): Promise<RelationEdge[]>;
    /** 返回节点属性；年龄等派生字段由服务端存储值直接提供。 */
    attributes(name: string): Promise<PersonNode | undefined>;
    /** from_name/to_name为关系两端，max_depth限制1至8跳；按原图谱契约返回有向无环简单路径。 */
    paths(from_name: string, to_name: string, options?: {
        max_depth?: number;
    }): Promise<GraphPath[]>;
    /** 返回某人的关系网。 */
    neighborhood(name: string, options?: {
        max_depth?: number;
    }): Promise<Array<{
        name: string;
        label: string;
        depth: number;
    }>>;
}
export {};
