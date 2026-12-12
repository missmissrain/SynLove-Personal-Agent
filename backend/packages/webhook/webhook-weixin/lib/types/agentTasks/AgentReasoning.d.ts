export declare class AgentReasoning {
    private role;
    private notice;
    /** role为固定内部角色；不从用户消息或工具参数接收。 */
    constructor(role: 'presenter' | 'worker');
    /** 无参数；每步从 Core 读取最新设置；失联时返回空档位并记录诊断。 */
    read_level(): Promise<string | undefined>;
    /** agent为真实会话；最外层请求中间件在模型路由确定后处理强度，不改在途请求。 */
    attach_agent(agent: any): void;
    /** requested/effective为档位，mode为兼容状态；变化时记录一次，不含消息和凭据。 */
    private report_state;
}
