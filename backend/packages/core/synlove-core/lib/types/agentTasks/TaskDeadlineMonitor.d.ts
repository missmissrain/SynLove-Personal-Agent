/**
 * 后台期限预警：在临近截止时给主人格真实进度，由主人格询问用户续时。
 * 参数 runtime 为唯一运行器、bridge 为串行通知桥；默认提前五分钟，短任务提前其时限的十二分之一。
 * 不自动延长，不改最终结果，提醒以原通道和独立去重身份持久投递。
 */
export declare class TaskDeadlineMonitor {
    private runtime;
    private bridge;
    retries: Map<string, number>;
    /** runtime/bridge 为宿主对象，不接收模型构造的期限或目标。 */
    constructor(runtime: any, bridge: any);
    /** task、entry、deadline 为运行快照；完成、取消、延期或过期后拒绝旧提醒。 */
    is_current(task: any, entry: any, deadline: number): boolean;
    /** 无参数；由结果桥串行调用，失败仅延迟当前提醒，不阻塞最终结果或其他任务。 */
    pump_notices(): Promise<void>;
}
