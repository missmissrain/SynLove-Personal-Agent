import { TaskStore } from './TaskStore.ts';
import { TaskMcpServer } from './TaskMcpServer.ts';
import { WorkerSessionFactory } from './WorkerSessionFactory.ts';
import { TaskResultCollector } from './TaskResultCollector.ts';
import { PresenterEventBridge } from './PresenterEventBridge.ts';
import { TaskProgressCache } from './TaskProgressCache.ts';
export declare class TaskRuntime {
    private ctx;
    root: string;
    static instances: WeakMap<object, TaskRuntime>;
    store: TaskStore;
    /** 每个任务一份进度缓存，任务结束后保留以支持结果核对。 */
    progress: TaskProgressCache;
    mcp: TaskMcpServer;
    factory: WorkerSessionFactory;
    collector: TaskResultCollector;
    bridge: PresenterEventBridge;
    config: any;
    active: Map<string, any>;
    channels: Map<string, any>;
    attached: WeakSet<object>;
    owner: `${string}-${string}-${string}-${string}-${string}`;
    ready: Promise<void>;
    timer: any;
    stopped: boolean;
    pumping: boolean;
    closing?: Promise<void>;
    runs: Set<Promise<void>>;
    worker_setup?: (ctx: any, task: any) => void;
    /** ctx 为宿主，root 为生产路径，config 为已读取本机参数；tests 可注入 factory。 */
    constructor(ctx: any, root: string, config: any, factory?: any);
    /** ctx为Core作用域，options.workspace_path为所属工程根；不读取微信环境或猜测其他工程。 */
    static for_host(ctx: any, options: any): TaskRuntime | undefined;
    /** session 为主会话ID；通道回调判断是否为自动结果处理轮次。 */
    is_presenting(session: string): boolean;
    /** 无参数；仅给内部表达会话工厂读取宿主，不暴露给模型工具。 */
    host_context(): any;
    /** 无参数；旧租约或已停止实例不能继续提交状态。 */
    assert_owner(): void;
    /** kind 为事件名，data 仅包含任务元数据，不输出用户正文、地址或凭据。 */
    log_event(kind: string, data: any): void;
    /** channel 为真实通道，handler 由该通道装配，模型不能设置。 */
    register_channel(channel: string, handler: any): () => void;
    /** options 为部署模型路由，workspace 为部署目录；无模型调用地验证真实执行预设并清理探针会话。 */
    check_worker(options: any, workspace: string): Promise<number>;
    /** 无参数；返回主人格获准的任务管理与只读记忆工具名，不包含控制和记忆写入。 */
    presenter_tool_names(): string[];
    /** agent 为主会话，origin 为宿主构造的不可变发送目标；返回注入消息的来源ID。 */
    note_input(agent: any, origin: any): string;
    /** agent 为新建或恢复主人格；限制对真实调用生效，而不是只隐藏工具名。 */
    attach_presenter(agent: any, options: any): Promise<void>;
    /** owner 为会话令牌绑定对象；取最近真实用户消息的来源，不让完成事件取得提交权限。 */
    current_origin(owner: any, id?: string, unique?: boolean): any;
    /** owner 来自能力令牌，name 与 args 为已验证的五工具请求。 */
    call_tool(owner: any, name: string, args: any): Promise<any>;
    /** 无参数；并发有界，每个任务一个独立执行会话与上下文，完成通知独立于执行名额。 */
    pump_tasks(): Promise<void>;
    /** entry 为唯一执行登记；超时取消、不自动重放副作用，并始终保存结果。 */
    run_task(entry: any): Promise<void>;
    /** entry为运行登记，timeoutMs为从任务开始计算的总预算；最多两小时，拒绝已过期的期限。 */
    arm_timeout(entry: any, timeoutMs: number): void;
    /** 无参数；先停止接单并取消实际会话，结果待办保留供下次启动补投。 */
    close_runtime(): Promise<void>;
}
