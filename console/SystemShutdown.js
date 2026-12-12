/**
 * 功能：通过控制台 HTTP 请求完整退出 SynLove。
 * 实现：完整退出交给 Facts 守护服务统一暂停并停栈，GUI 不读取配置或执行脚本。
 * 注册参数：url 为本机控制台地址，log 为诊断记录函数；默认不发起请求。
 */
const { NodeHttpClient } = require('../kernel/transport/NodeHttpClient.cjs')
class SystemShutdown {
  /** url 为本机控制台地址；log 为诊断函数。 */
  constructor(url, log) { this.url = url; this.log = log; this.running = null }

  /** 无参数；幂等提交完整退出，只有 Facts 接受后才报告成功。 */
  stop_system() {
    if (this.running) return this.running
    this.running = this.submit().finally(() => { this.running = null })
    return this.running
  }

  /** 无参数；向本机控制台发送固定完整退出动作并验证确认回执。 */
  async submit() {
    const target = new URL('/api/service', this.url)
    if (target.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(target.hostname))
      throw new Error('完整退出只允许本机控制台')
    const response = await NodeHttpClient.request(target, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'quit' }),
      redirect: 'error', signal: AbortSignal.timeout(15000),
    })
    if (!response.ok) throw new Error(`完整退出未被服务接受：HTTP ${response.status}`)
    const result = await response.json()
    if (result?.ok !== true || !Number.isInteger(result.pid) || result.pid <= 0)
      throw new Error('完整退出回执无效')
    this.log('完整退出已交给 Facts 服务，进程号：', String(result.pid))
    return result
  }
}

module.exports = { SystemShutdown }
