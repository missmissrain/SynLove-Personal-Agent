/**
 * 功能：把外部 Codex 已完成任务经微信持久出站通道通知用户。
 * 实现：会话库与 rollout 只由 coding 插件读取；本类负责首次基线、去重和投递。
 * 注册参数：store 为通知水位，push 为通道投递；client 可注入插件传输替身。
 */
import { CodingPluginClient } from '../../../../../../../kernel/transport/CodingPluginClient.ts';
/** 通道投递回调。 */
export type WatchPush = (user_id: string, text: string) => void | Promise<void>;
/** 构造参数由微信连接器提供。 */
export interface CodexWatcherOptions {
    readonly store: any;
    readonly push: WatchPush;
    readonly poll_ms?: number;
    readonly summary_limit?: number;
    readonly client?: CodingPluginClient;
}
/** Codex 外部任务通知调度器。 */
export declare class CodexWatcher {
    private readonly store;
    private readonly push;
    private readonly poll_ms;
    private readonly summary_limit;
    private client?;
    private timer;
    private sweeping;
    private seeded;
    /** options 为通知水位、投递及轮询参数；无本地 Codex 数据访问。 */
    constructor(options: CodexWatcherOptions);
    /** 无参数；启动单一轮询并建立首次基线。 */
    start(): void;
    /** 无参数；停止轮询，不操作编码插件进程。 */
    stop(): void;
    /** 无参数；执行一轮插件快照读取与去重投递。 */
    sweep_once(): Promise<void>;
    /** 无参数；仅从插件获取最近会话，按事件指纹通知。 */
    private sweep;
}
