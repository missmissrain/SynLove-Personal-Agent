/**
 * 任务通知送达追踪：将执行结束、通道入队、实际送达和等待凭据分别持久记录。
 * 参数runtime为唯一任务运行器；复用任务SQLite句柄，不创建发送队列，不重放任务。
 */
export declare class TaskNoticeTracker {
    private readonly runtime;
    /** runtime含store、channels及脱敏log_event；初始化兼容旧数据库。 */
    constructor(runtime: any);
    /** taskId、receipt为宿主任务和原通道回执；这里只标记queued，不能当成用户已收到。 */
    record_queued(taskId: string, receipt: string): void;
    /** taskId为任务ID；返回独立送达状态，供主人格查询，未知不能声称已报备。 */
    get_delivery(taskId: string): any;
    /** 无参数；轮询原通道回执。旧记录通过稳定幂等键恢复回执，不重复执行或重新润色。 */
    refresh_delivery(): Promise<void>;
}
