/** 功能：Node HTTP 公共层类型；url 为绝对地址，options 为标准请求参数，返回原始响应。 */
export class NodeHttpClient {
  /** url 为 HTTP(S) 地址；options 保留正文、鉴权与取消信号，不自动重试。 */
  static request(url: string | URL, options?: RequestInit): Promise<Response>
}
