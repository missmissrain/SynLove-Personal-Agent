/**
 * 功能：通过记忆插件公共 MCP 读写主动研究记事簿。
 * 实现：只传固定操作与 JSON 参数，不打开本地数据目录或保存第二份状态。
 * 注册参数：可注入 ServiceRpcClient；默认由统一服务目录解析插件地址与凭据。
 */
import { ServiceRpcClient } from '../../../../../../../kernel/transport/ServiceRpcClient.ts';
/** 记事簿条目。 */
export interface NotebookEntry {
    readonly id: string;
    readonly topic_id: string;
    readonly kind: string;
    readonly title: string;
    readonly summary: string;
    readonly sources: readonly string[];
    readonly created_at: number;
    readonly fresh_hours: number;
    readonly mentioned_at?: number;
}
/** 提醒状态。 */
export interface NotebookState {
    readonly version: number;
    readonly next_nudge_at?: number;
    readonly last_nudge_at?: number;
}
/** 记忆插件记事簿客户端。 */
export declare class NotebookClient {
    private readonly rpc;
    constructor(rpc?: ServiceRpcClient);
    /** operation/params 为固定记事簿动作及参数；返回插件结构化回执。 */
    private call;
    /** 无参数；读取全部条目供主动研究去重。 */
    entries(): Promise<NotebookEntry[]>;
    /** input 为新条目；请求记忆插件持久追加并返回条目。 */
    append(input: Omit<NotebookEntry, 'id' | 'mentioned_at' | 'created_at'> & {
        created_at?: number;
    }): Promise<NotebookEntry>;
    /** id 为稳定条目编号；返回条目或 undefined。 */
    get(id: string): Promise<NotebookEntry | undefined>;
    /** days/now/limit 为时间窗、当前毫秒及数量；按新到旧读取。 */
    recent(days: number, now: number, limit?: number): Promise<NotebookEntry[]>;
    /** query/now/limit 为关键词、当前毫秒及数量；返回匹配条目。 */
    search(query: string, now: number, limit?: number): Promise<NotebookEntry[]>;
    /** days/now 为时间窗与当前毫秒；返回未提及条目。 */
    unread(days: number, now: number): Promise<NotebookEntry[]>;
    /** ids/at 为已播条目编号及时间；由记忆插件原子标记。 */
    mark_mentioned(ids: readonly string[], at: number): Promise<void>;
    /** 无参数；读取记忆插件提醒水位。 */
    state(): Promise<NotebookState>;
    /** patch 为提醒水位；由记忆插件原子写入。 */
    set_state(patch: Partial<NotebookState>): Promise<void>;
    /** entry/now 为条目和当前时间；判断内容是否仍新鲜。 */
    static fresh(entry: NotebookEntry, now: number): boolean;
    /** entry/now 为条目和当前时间；返回已过去的小时数。 */
    static age_hours(entry: NotebookEntry, now: number): number;
}
export declare function shared_notebook(): NotebookClient;
