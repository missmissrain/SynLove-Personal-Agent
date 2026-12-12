/** 功能：OpenCode 外部任务通知只消费 coding 插件快照；注册参数见源码。 */
import type { CodingPluginClient } from '../../../../../../../kernel/transport/CodingPluginClient.ts';
export type WatchPush = (user_id: string, text: string) => void | Promise<void>;
export interface OpencodeWatcherOptions {
    readonly store: any;
    readonly push: WatchPush;
    readonly poll_ms?: number;
    readonly summary_limit?: number;
    readonly idle_ms?: number;
    readonly client?: CodingPluginClient;
}
export declare class OpencodeWatcher {
    constructor(options: OpencodeWatcherOptions);
    start(): void;
    stop(): void;
    sweep_once(): Promise<void>;
}
