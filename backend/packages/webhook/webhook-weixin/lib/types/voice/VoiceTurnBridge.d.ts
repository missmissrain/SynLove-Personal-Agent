export declare class VoiceTurnBridge {
    private resolve;
    private prompt;
    private server?;
    private busy;
    /** resolve返回已挂载主人格，prompt为语音下行约定；不接受远端会话选择。 */
    constructor(resolve: () => Promise<any>, prompt: string);
    /** 无参数；启动仅供本机语音网关调用的入口，拒绝浏览器来源与任意路径。 */
    start_bridge(): Promise<void>;
    /** 无参数；停止接收新语音，跟随主人格实例释放端口。 */
    stop_bridge(): void;
}
