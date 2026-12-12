/**
 * 功能：处理微信 /codex 指令和最终结果推送。
 * 实现：使用 coding 插件持久任务 ID 查询、取消及续会话；只推最终答复，不启动本机 CLI。
 * 注册参数：store 为会话元数据接口，push 为持久出站回调，workspace 为已登记工作区。
 */
import { CodingPluginClient } from '../../../../../../../kernel/transport/CodingPluginClient.ts';
/** 向微信持久出站通道投送文本。 */
export type CodexPush = (text: string, kind: 'progress' | 'assistant' | 'error') => void;
/** 已解析的 Codex 命令。 */
export interface CodexCommand {
    readonly action: 'run' | 'stop' | 'status' | 'help' | 'new';
    readonly text: string;
}
/** text 为微信正文；识别 /codex 指令及动作。 */
export declare function parse_codex_command(text: string): CodexCommand | undefined;
/** 微信 Codex 桥只持有任务引用，进程与结果属于 coding 插件。 */
export declare class CodexBridge {
    private readonly store;
    private readonly push;
    private coding_client?;
    private readonly tasks;
    private readonly workspace;
    /** store/push 为状态及出站依赖；workspace 为服务端登记的目录或别名。 */
    constructor(store: any, push: (user_id: string, session_id: string, text: string, kind: 'progress' | 'assistant' | 'error', context_token?: string) => void | Promise<void>, workspace?: string, client?: CodingPluginClient);
    /** 无参数；延迟取得插件传输，测试可注入同协议客户端。 */
    private coding;
    /** user_id/session_id/command 为微信任务身份与指令；context_token 保持原投递上下文。 */
    handle(user_id: string, session_id: string, command: CodexCommand, context_token?: string): Promise<void>;
    /** user_id 为微信用户；按插件回执取消原任务。 */
    stop(user_id: string): Promise<boolean>;
    /** user_id 为微信用户；只反映本实例已确认的运行任务。 */
    is_running(user_id: string): boolean;
    /** user_id 为微信用户；读取上次 Codex 线程 ID。 */
    thread_for(user_id: string): Promise<string | undefined>;
    /** user_id 为微信用户；读取可跨连接器重启恢复的任务 ID。 */
    private job_for;
    /** user_id/session_id/id 为已提交任务；向用户展示插件当前状态。 */
    private report_status;
    /** user_id/session_id/task 为一次请求；同一任务 ID 只提交一次并轮询到终态。 */
    private run;
}
