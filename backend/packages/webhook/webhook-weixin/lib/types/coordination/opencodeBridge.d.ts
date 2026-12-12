/**
 * 功能：处理微信 /opencode 指令、模型降级授权和最终答复。
 * 实现：编码插件持有可取消任务；前两级连通故障才自动降级，第三模型须经用户同意。
 * 注册参数：store 为会话状态接口，push 为持久出站回调，workspace 为已登记工作区。
 */
import { CodingPluginClient } from '../../../../../../../kernel/transport/CodingPluginClient.ts';
/** 已解析的 OpenCode 指令。 */
export interface OpencodeCommand {
    readonly action: 'run' | 'stop' | 'status' | 'help' | 'new' | 'yes' | 'no';
    readonly text: string;
}
/** text 为微信正文；识别 OpenCode 命令和模型确认。 */
export declare function parse_opencode_command(text: string): OpencodeCommand | undefined;
/** 微信 OpenCode 桥只持有插件任务引用及模型授权状态。 */
export declare class OpencodeBridge {
    private coding_client?;
    private readonly tasks;
    private readonly pending;
    private readonly approvals;
    private readonly chain;
    private readonly workspace;
    private readonly store;
    private readonly push;
    /** store/push 为状态和投递接口；server_url 保留旧注入签名，服务地址由插件目录解析。 */
    constructor(store: any, push: (user_id: string, session_id: string, text: string, kind: 'progress' | 'assistant' | 'error', context_token?: string) => void | Promise<void>, server_url?: string, workspace?: string, client?: CodingPluginClient);
    /** 无参数；延迟取得插件传输，测试可注入同协议客户端。 */
    private coding;
    /** user_id 为微信用户；确认用户的火山授权仍在有效期内。 */
    private has_volcengine_approval;
    /** user_id/session_id/command 为微信命令；context_token 为原投递上下文。 */
    handle(user_id: string, session_id: string, command: OpencodeCommand, context_token?: string): Promise<void>;
    /** user_id/session_id/task 为待执行任务；models 只含可自动尝试的模型。 */
    private try_chain;
    /** user_id 为微信用户；取消插件登记的原任务。 */
    stop(user_id: string): Promise<boolean>;
    /** user_id 为微信用户；取可跨连接器重启恢复的任务 ID。 */
    private job_for;
    /** user_id/session_id/task/model 为本次运行；返回完成与连通故障结论。 */
    private run;
}
