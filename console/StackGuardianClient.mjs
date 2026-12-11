/**
 * 功能：把控制台整栈守护卡片的读写转给 Facts 服务。
 * 实现：只发送固定 HTTP 路径，不读取守护配置、日志或启动本地进程。
 * 注册参数：endpoint 为返回 Facts 端点的函数，无默认值。
 */
export class StackGuardianClient {
  /** endpoint 为 Facts 端点提供函数；保存依赖供后续请求使用。 */
  constructor(endpoint) { this.endpoint = endpoint }

  /** action 为固定操作名，body 为可选参数；返回 Facts 所拥有的原始状态。 */
  request(action, body) {
    if (!['snapshot', 'config', 'pause', 'resume', 'ping', 'check', 'control'].includes(action)) {
      throw new Error('未知整栈守护操作')
    }
    const path = action === 'snapshot' ? '/facts/stack' : `/facts/stack/${action}`
    return this.endpoint().client.request(action === 'snapshot' ? 'GET' : 'POST', path, body)
  }
}
