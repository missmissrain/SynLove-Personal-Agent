/** 功能：Core的微信通道适配器，只把协议操作交给Channels，不访问平台或持有机器人凭据。
 * 实现：保持会话编排使用的类型接口，媒体经规范Base64传递，取消传至所属协议进程。
 * 注册参数：base_url为Channels连接器入口，token为不可逆账号标识，均来自Channels启动元数据。
 */
import { ChannelConnectorClient } from '../../../../../../kernel/transport/ChannelConnectorClient.ts'
import type { IlinkClientOptions, IlinkGetUpdatesResponse, IlinkMessage, IlinkSendMessageInput } from '../../../../../../kernel/channels/WeixinProtocol.ts'

export class IlinkClient {
  private readonly rpc: ChannelConnectorClient

  /** options为所属服务返回的元数据，拒绝旧直连配置和测试用裸HTTP注入。 */
  constructor(options: IlinkClientOptions) {
    if (!/^[a-f0-9]{64}$/.test(options.token) || options.fetch_impl)
      throw new Error('Core只能使用Channels提供的脱敏连接器配置')
    this.rpc = new ChannelConnectorClient(options.base_url)
  }

  /** cursor为Facts持有的接收游标；signal取消同一个长轮询。 */
  get_updates(cursor: string, signal?: AbortSignal): Promise<IlinkGetUpdatesResponse> {
    return this.rpc.call('weixin.get_updates', { cursor }, signal, 50_000)
  }

  /** input为出站信封；协议退避和重试只在所属服务执行。 */
  send_message_with_retry(input: IlinkSendMessageInput, signal?: AbortSignal): Promise<void> {
    return this.rpc.call('weixin.send_message_with_retry', { ...input }, signal)
  }

  /** signal为取消信号；请求所属服务报告连接开始。 */
  notify_start(signal?: AbortSignal): Promise<void> { return this.rpc.call('weixin.notify_start', {}, signal) }

  /** signal为取消信号；请求所属服务报告连接结束。 */
  notify_stop(signal?: AbortSignal): Promise<void> { return this.rpc.call('weixin.notify_stop', {}, signal) }

  /** media为平台媒体引用；下载和加解密由Channels完成，Core只接收会话附件字节。 */
  async download_media(media: { full_url?: string; encrypt_query_param?: string; aes_key?: string }, signal?: AbortSignal): Promise<Buffer> {
    const value = await this.rpc.call<{ dataBase64: string }>('weixin.download_media', { ...media }, signal)
    if (typeof value?.dataBase64 !== 'string') throw new Error('Channels媒体响应无效')
    const data = Buffer.from(value.dataBase64, 'base64')
    if (data.toString('base64') !== value.dataBase64) throw new Error('Channels媒体编码无效')
    return data
  }

  /** input为图片及说明；完整发送链路由所属服务处理，Core不直接接触CDN。 */
  send_image(input: { to_user_id: string; data: Uint8Array; context_token?: string; caption?: string }, signal?: AbortSignal): Promise<void> {
    const { data, ...rest } = input
    return this.rpc.call('weixin.send_image', { ...rest, dataBase64: Buffer.from(data).toString('base64') }, signal)
  }
}

export type { IlinkMessage }
