/**
 * 单一任务 MCP：同宿主进程的随机回环 HTTP 端口；会话令牌绑定归属，不接收模型提供的用户与回调地址。
 * 参数 runtime 为任务服务；请求上限 64KiB，工具只提交/查询/补充/取消/读取结果，不等待长任务完成。
 */
import { type Server } from 'node:http';
export declare class TaskMcpServer {
    private runtime;
    server?: Server;
    url: string;
    tokens: Map<string, any>;
    /** runtime 为唯一任务运行器，不能通过请求替换。 */
    constructor(runtime: any);
    /** 无参数；端口由操作系统分配，不增加服务进程或固定端口冲突。 */
    start_server(): Promise<void>;
    /** owner 为宿主提供的会话信息；临时令牌永不进入模型参数。 */
    bind_owner(owner: any): string;
    /** token 为已释放主人格的临时能力令牌。 */
    revoke_owner(token: string): void;
    /** 无参数；返回稳定的七个工具，避免每轮工具前缀变化。 */
    list_tools(): any[];
    /** 无参数；关闭本运行器的监听并撤销所有临时令牌。 */
    close_server(): Promise<void>;
}
