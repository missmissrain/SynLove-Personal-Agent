/** 功能：QQ通道的共享目标及投递回执契约；注册参数无，不含任何存储或凭据解析。 */
/** 发送目标：单聊按用户 openid，群聊按群 openid。 */
export interface QqSendTarget {
  /** 用户 openid（单聊） */
  readonly userOpenid?: string
  /** 群 openid（群聊） */
  readonly groupOpenid?: string
}

/** 发送结果：ok=false 时带可核对的原因。 */
export interface QqSendResult {
  readonly ok: boolean
  /** 实际走的通道：passive=带 msg_id 回复，active=主动推送 */
  readonly mode: 'passive' | 'active'
  /** 官方返回的 msg id（成功时） */
  readonly id?: string
  /** 失败原因（HTTP 状态 / err_code / message） */
  readonly error?: string
}
