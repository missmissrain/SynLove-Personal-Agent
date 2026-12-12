/**
 * 后台任务唯一状态库：保存入站来源、幂等任务、执行终态、总结与待推送正文。
 * 参数 path 为本机 SQLite 路径；默认由 TaskRuntime 指向 runtime/agentTasks/taskStore.sqlite。
 */
import type { DatabaseSync } from 'node:sqlite';
export declare class TaskStore {
    db: DatabaseSync;
    /** path 为固定本机数据库；不接受模型提供的路径。 */
    constructor(path: string);
    /** id 为稳定入站 ID，session 为主会话；data 只接受宿主构造的原通道信息。 */
    save_origin(id: string, session: string, data: any): void;
    /** id 与 session 必须同时匹配，防止串用户。 */
    get_origin(id: string, session: string): any;
    /** session、key 为宿主归属及幂等键；重复请求返回原任务。 */
    create_task(session: string, key: string, origin: any, request: string, kind: string, timeoutMs?: number): any;
    /** id 为任务 ID，session 为当前权限范围，不能跨会话读取。 */
    get_task(id: string, session: string): any;
    /** session 为空时仅供运行器使用，否则仅列当前会话。 */
    list_tasks(session?: string): any[];
    /** phase 为执行或通知阶段；只扫描有索引的未处理记录，历史任务不反复加载。 */
    pending_tasks(phase: 'work' | 'notice'): any[];
    /** id 为已验证任务；字段由宿主限定，永不拼接模型列名。 */
    update_task(id: string, patch: any): void;
    /** id、deadline 为宿主任务和当前截止时间；读取该期限的持久提醒，重试不重复润色。 */
    get_deadline_notice(id: string, deadline: number): any;
    /** id、deadline、text 为已核验任务和主人格完整回复；同一截止时间只保存一次。 */
    save_deadline_notice(id: string, deadline: number, text: string): void;
    /** id、deadline 为原提醒身份；仅在原通道已接收入队后标记，最终结果去重独立。 */
    queue_deadline_notice(id: string, deadline: number): void;
    /** taskId、receipt、status、error 为通道送达事实；只由 Core 任务仓储维护通知状态。 */
    save_notice_delivery(taskId: string, receipt: string, status: string, error?: string | null): void;
    /** taskId 为任务编号；返回独立送达状态，未知状态不被解释为已送达。 */
    get_notice_delivery(taskId: string): any;
    /** cutoff 为通知重试时间界限；返回任务与通知回执的受控联合快照。 */
    list_pending_notice_deliveries(cutoff: number): any[];
    /** 无参数；运行中的旧进程不可安全重放，改为中断并产生持久通知待办。 */
    recover_tasks(): void;
    /** owner 为本运行器随机身份；只有取得/续约者允许写任务状态。 */
    claim_lease(owner: string): boolean;
    /** owner 为当前身份；过期或被替代时拒绝旧回调提交。 */
    has_lease(owner: string): boolean;
    /** owner 为当前身份；仅释放自己持有的租约。 */
    release_lease(owner: string): void;
    /** row 为数据库记录；只解析宿主保存的来源对象。 */
    private decode_row;
    /** 无参数；关闭当前运行器拥有的句柄。 */
    close_store(): void;
}
