/** 功能：通道协议进程的脱敏诊断；实现：经私有JSON行事件交给Channels唯一仓储。
 * 注册参数：scope/event为分类；fields只保留显式允许的计数、状态及不可逆指纹。
 */
export class ChannelProbe {
  /** scope/event为事件类型；fields为协议诊断；不得记录地址、正文或凭据片段。 */
  static write_probe(scope: string, event: string, fields: Record<string, unknown>): void {
    const allowed = ['ret', 'errcode', 'items', 'text_len', 'token_hash', 'context_token_hash',
      'has_context_token', 'app_id', 'app_client_version', 'phase', 'expires_at', 'pid', 'errorType', 'outbound_id', 'status', 'attempt']
    try {
      process.stdout.write(JSON.stringify({ kind: 'probe', event: { at: new Date().toISOString(), scope, event,
        data: Object.fromEntries(Object.entries(fields).filter(([key]) => allowed.includes(key))) } }) + '\n')
    } catch { /* 诊断失败不能改变通道协议结果。 */ }
  }
}
