/**
 * 功能：Node 服务及桌面壳统一发起 HTTP 请求。
 * 实现：校验 URL 协议，默认拒绝重定向；调用方继续负责服务协议和响应验证。
 * 注册参数：url 为绝对 HTTP(S) 地址，options 为 fetch 标准选项；默认无认证和正文。
 */
class NodeHttpClient {
  /** url 为完整地址，options 为请求方法、头、正文与超时信号；返回原始 Response。 */
  static async request(url, options = {}) {
    const target = new URL(url)
    if (!['http:', 'https:'].includes(target.protocol) || target.username || target.password)
      throw new Error('HTTP 服务地址非法')
    return fetch(target, { redirect: 'error', ...options })
  }
}

module.exports = { NodeHttpClient }
