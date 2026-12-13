import type { IlinkClientOptions, IlinkGetUpdatesResponse, IlinkMessage, IlinkSendMessageInput } from '../../../../../../../kernel/channels/WeixinProtocol.ts';
export declare class IlinkClient {
    private readonly rpc;
    /** options为所属服务返回的元数据，拒绝旧直连配置和测试用裸HTTP注入。 */
    constructor(options: IlinkClientOptions);
    /** cursor为Facts持有的接收游标；signal取消同一个长轮询。 */
    get_updates(cursor: string, signal?: AbortSignal): Promise<IlinkGetUpdatesResponse>;
    /** input为出站信封；协议退避和重试只在所属服务执行。 */
    send_message_with_retry(input: IlinkSendMessageInput, signal?: AbortSignal): Promise<void>;
    /** signal为取消信号；请求所属服务报告连接开始。 */
    notify_start(signal?: AbortSignal): Promise<void>;
    /** signal为取消信号；请求所属服务报告连接结束。 */
    notify_stop(signal?: AbortSignal): Promise<void>;
    /** media为平台媒体引用；下载和加解密由Channels完成，Core只接收会话附件字节。 */
    download_media(media: {
        full_url?: string;
        encrypt_query_param?: string;
        aes_key?: string;
    }, signal?: AbortSignal): Promise<Buffer>;
    /** input为图片及说明；完整发送链路由所属服务处理，Core不直接接触CDN。 */
    send_image(input: {
        to_user_id: string;
        data: Uint8Array;
        context_token?: string;
        caption?: string;
    }, signal?: AbortSignal): Promise<void>;
}
export type { IlinkMessage };
