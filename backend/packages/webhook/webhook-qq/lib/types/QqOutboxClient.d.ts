import type { QqSendTarget } from '../../../../../../kernel/channels/QqProtocol.ts';
export declare class QqOutboxClient {
    private readonly rpc;
    /** base为已校验的Channels元数据入口；不读取Core以外的文件。 */
    constructor(base: string);
    /** reply为会话已生成的正文和目标；返回所属服务持久确认后的记录ID，不直接发送。 */
    enqueue_reply(reply: {
        text: string;
        target: QqSendTarget;
        msgId?: string;
        dedupeKey?: string;
    }): Promise<string>;
    /** id为已入队记录；只查询所属服务，不推测平台最终送达状态。 */
    delivery_status(id: string): Promise<{
        status: string;
        error?: string;
    }>;
}
