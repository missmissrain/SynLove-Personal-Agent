/** 记事簿的记忆插件 MCP 客户端；运行时不打开本地数据目录。 */
import { ServiceRpcClient } from '../../../../../../../kernel/transport/ServiceRpcClient.js';
import { service_config } from '../../../../../../../kernel/registry/ServiceCatalog.js';

export class NotebookClient {
    /** rpc 为可选插件传输替身；默认读取统一服务目录。 */
    constructor(rpc) {
        this.rpc = rpc ?? new ServiceRpcClient(service_config('plugins'), 'plugins');
    }
    /** operation/params 为固定动作及参数；返回插件结构化回执。 */
    async call(operation, params = {}) {
        return await this.rpc.call('notebook_call', { operation, params });
    }
    /** 无参数；读取全部条目。 */
    async entries() { return (await this.call('notebook_entries')).entries; }
    /** input 为新条目；持久追加。 */
    async append(input) { return (await this.call('notebook_append', { ...input })).entry; }
    /** id 为条目编号；读取条目。 */
    async get(id) { return (await this.call('notebook_get', { id })).entry ?? undefined; }
    /** days/now/limit 为近期查询参数。 */
    async recent(days, now, limit = 8) { return (await this.call('notebook_recent', { days, now, limit })).entries; }
    /** query/now/limit 为关键词查询参数。 */
    async search(query, now, limit = 8) { return (await this.call('notebook_search', { query, now, limit })).entries; }
    /** days/now 为未提及查询参数。 */
    async unread(days, now) { return (await this.call('notebook_unread', { days, now })).entries; }
    /** ids/at 为已播条目及时间。 */
    async mark_mentioned(ids, at) { await this.call('notebook_mark_mentioned', { ids: [...ids], now: at }); }
    /** 无参数；读取提醒水位。 */
    async state() { return await this.call('notebook_state'); }
    /** patch 为提醒水位补丁。 */
    async set_state(patch) { await this.call('notebook_set_state', { patch }); }
    /** entry/now 为条目和当前时间；判断时效。 */
    static fresh(entry, now) { return now - entry.created_at <= entry.fresh_hours * 3600000; }
    /** entry/now 为条目和当前时间；返回小时数。 */
    static age_hours(entry, now) { return Math.max(0, Math.round((now - entry.created_at) / 3600000)); }
}

let shared_instance;
/** 进程内共享传输客户端，不保存记事簿状态。 */
export function shared_notebook() {
    shared_instance ??= new NotebookClient();
    return shared_instance;
}
