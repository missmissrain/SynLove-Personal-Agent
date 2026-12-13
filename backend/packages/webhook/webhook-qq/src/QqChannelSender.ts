/** 功能：Core的QQ投递适配器；实现：只经Channels发送，附件由Core读出后交付字节。
 * 注册参数：base为Channels连接器入口，marker必须为脱敏启动标识；不接收机器人密钥。
 */
import { readFile } from 'node:fs/promises'
import { basename } from 'node:path'
import { ChannelConnectorClient } from '../../../../../kernel/transport/ChannelConnectorClient.ts'
import type { QqSendTarget, QqSendResult } from '../../../../../kernel/channels/QqProtocol.ts'

export class QqChannelSender {
  private readonly rpc: ChannelConnectorClient

  /** base/marker为通道元数据；旧直连凭据必须先迁移，不能静默保留旁路。 */
  constructor(base: string, marker: string) {
    if (marker !== 'synlove-channel-proxy') throw new Error('QQ必须使用Channels脱敏启动配置')
    this.rpc = new ChannelConnectorClient(base)
  }

  /** target/text/msgId为信封；progress保留持久队列的分段回执，receiptId由所属Facts出箱提供。 */
  async send_text(target: QqSendTarget, text: string, msgId?: string, progress?: {
    sent_parts: readonly number[]; on_sent: (index: number) => void; receiptId?: string
  }): Promise<QqSendResult> {
    try {
      const result = await this.rpc.call<QqSendResult & { sentParts: number[] }>('qq.send_text', {
        target, text, msgId, sentParts: progress?.sent_parts || [], receiptId: progress?.receiptId,
      })
      if (typeof result?.ok !== 'boolean' || !['passive', 'active'].includes(result.mode) || !Array.isArray(result.sentParts))
        throw new Error('QQ投递回执无效')
      for (const index of result.sentParts) {
        if (!Number.isSafeInteger(index) || index < 0) throw new Error('QQ分段回执无效')
        if (!progress?.sent_parts.includes(index)) progress?.on_sent(index)
      }
      return result
    } catch (error) {
      return { ok: false, mode: msgId ? 'passive' : 'active', error: error instanceof Error ? error.name : 'Error' }
    }
  }

  /** target/file/msgId为目标、Core已有的会话附件及回复上下文；Channels不打开此路径。 */
  async send_media(target: QqSendTarget, file: string, msgId?: string): Promise<QqSendResult> {
    try {
      const data = await readFile(file)
      return await this.rpc.call('qq.send_media', { target, msgId, fileName: basename(file), dataBase64: data.toString('base64') })
    } catch (error) {
      return { ok: false, mode: msgId ? 'passive' : 'active', error: error instanceof Error ? error.name : 'Error' }
    }
  }
}
