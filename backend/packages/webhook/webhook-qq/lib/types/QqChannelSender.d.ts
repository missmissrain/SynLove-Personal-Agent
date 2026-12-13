import type { QqSendTarget, QqSendResult } from '../../../../../../kernel/channels/QqProtocol.ts';
export declare class QqChannelSender {
    private readonly rpc;
    /** base/marker为通道元数据；旧直连凭据必须先迁移，不能静默保留旁路。 */
    constructor(base: string, marker: string);
    /** target/text/msgId为信封；progress保留持久队列的分段回执，receiptId由所属Facts出箱提供。 */
    send_text(target: QqSendTarget, text: string, msgId?: string, progress?: {
        sent_parts: readonly number[];
        on_sent: (index: number) => void;
        receiptId?: string;
    }): Promise<QqSendResult>;
    /** target/file/msgId为目标、Core已有的会话附件及回复上下文；Channels不打开此路径。 */
    send_media(target: QqSendTarget, file: string, msgId?: string): Promise<QqSendResult>;
}
