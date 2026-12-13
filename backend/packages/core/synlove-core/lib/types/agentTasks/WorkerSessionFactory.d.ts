export declare class WorkerSessionFactory {
    private ctx;
    private root;
    private config;
    private setup?;
    /** ctx 必须来自连接器宿主而非主人格 Agent；config 不包含模型密钥。 */
    constructor(ctx: any, root: string, config: any, setup?: (ctx: any, task: any) => void);
    /** task 为已持久化任务，options 为实际模型路由；新会话没有父聊天 seed。 */
    create_worker(task: any, options: any, signal?: AbortSignal): Promise<any>;
}
