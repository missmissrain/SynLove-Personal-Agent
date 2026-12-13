/** 功能：Core提交QQ回复及查询回执的协议适配器，不维护发送队列或平台租约。
 * 注册参数：base为Channels固定协议入口；写入及派送均由所属服务执行。
 */
import { ChannelConnectorClient } from '../../../../../kernel/transport/ChannelConnectorClient.ts'
import type { QqSendTarget } from '../../../../../kernel/channels/QqProtocol.ts'

export class QqOutboxClient {
  private readonly rpc: ChannelConnectorClient

  /** base为已校验的Channels元数据入口；不读取Core以外的文件。 */
  constructor(base: string) { this.rpc = new ChannelConnectorClient(base) }

  /** reply为会话已生成的正文和目标；返回所属服务持久确认后的记录ID，不直接发送。 */
  async enqueue_reply(reply: { text: string; target: QqSendTarget; msgId?: string; dedupeKey?: string }): Promise<string> {
    const value = await this.rpc.call<{ id: string }>('qq.enqueue', { reply })
    if (typeof value?.id !== 'string' || !value.id) throw new Error('QQ出站入队回执无效')
    return value.id
  }

  /** id为已入队记录；只查询所属服务，不推测平台最终送达状态。 */
  delivery_status(id: string): Promise<{ status: string; error?: string }> {
    return this.rpc.call('qq.delivery_status', { id })
  }
}
