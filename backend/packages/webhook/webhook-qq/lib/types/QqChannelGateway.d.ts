export interface QqGatewayEvent {
    readonly t: string;
    readonly d: Record<string, unknown>;
}
export interface QqGatewayOptions {
    readonly baseUrl: string;
    readonly on_event: (event: QqGatewayEvent) => void | Promise<void>;
    readonly on_health?: (state: {
        phase: string;
        expires_at: number;
    }) => void;
    readonly log?: (message: string) => void;
}
export declare class QqChannelGateway {
    private readonly options;
    private readonly rpc;
    private controller;
    private generation;
    /** options为订阅入口和Core回调；不接受token回调或平台API地址。 */
    constructor(options: QqGatewayOptions);
    /** 无参数；幂等启动一个Core订阅，不创建第二个平台消费者。 */
    start(): void;
    /** 无参数；只停止Core订阅，Channels仍可将平台事件持久入Facts。 */
    stop(): void;
    /** generation/signal属于本次订阅；拒绝旧代次事件回调和确认，不自行重做发送。 */
    private run_loop;
}
