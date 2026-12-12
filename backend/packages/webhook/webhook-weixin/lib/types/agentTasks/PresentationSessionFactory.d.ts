export declare class PresentationSessionFactory {
    private runtime;
    /** runtime 提供宿主服务、当前模型选项和五个受限任务工具。 */
    constructor(runtime: any);
    /** agent 为真实主人格，task 为已落库任务；返回无父历史的新表达会话。 */
    create_session(agent: any, task: any): Promise<any>;
}
