/**
 * 功能：把外部 OpenCode 已完成会话经微信持久出站通道通知用户。
 * 实现：编码插件读取 OpenCode 数据库；本类只处理静默期、桥任务排除、去重及投递。
 * 注册参数：store 为通知水位，push 为通道投递，client 可注入插件传输替身。
 */
import { CodingPluginClient } from '../../../../../../../kernel/transport/CodingPluginClient.ts';
/** 通道投递回调。 */
export type WatchPush = (user_id: string, text: string) => void | Promise<void>;
/** 构造参数由微信连接器提供。 */
export interface OpencodeWatcherOptions {
    readonly store: any;
    readonly push: WatchPush;
    readonly poll_ms?: number;
    readonly summary_limit?: number;
    readonly idle_ms?: number;
    readonly client?: CodingPluginClient;
}
/** OpenCode 外部任务通知调度器。 */
export declare class OpencodeWatcher {
    private readonly store;
    private readonly push;
    private readonly poll_ms;
    private readonly summary_limit;
    private readonly idle_ms;
    private client?;
    private timer;
    private sweeping;
    private seeded;
    /** options 为通知水位、投递与节奏参数；不读取 OpenCode 数据文件。 */
    constructor(options: OpencodeWatcherOptions);
    /** 无参数；启动单一轮询并建立首次基线。 */
    start(): void;
    /** 无参数；停止轮询，不操作编码插件进程。 */
    stop(): void;
    /** 无参数；执行一轮插件快照读取与去重投递。 */
    sweep_once(): Promise<void>;
    /** 无参数；只从插件获取会话快照，按最后助手消息去重。 */
    private sweep;
    /** created_at 为会话创建时间；读取桥登记窗口以排除微信发起的任务。 */
    private within_bridge_window;
}
