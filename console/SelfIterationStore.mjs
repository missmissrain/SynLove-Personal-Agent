/** 功能：自迭代设置的GUI适配器，只通过公共传输访问主动服务。
 * 参数endpoint为目录解析回调，返回cfg/key；无本地配置或Windows任务回退。
 */
import { ServiceRpcClient } from '../kernel/transport/ServiceRpcClient.js'
export class SelfIterationStore {
  /** endpoint为动态目录查询，配置变化在下一次请求生效。 */
  constructor(endpoint) { this.endpoint = endpoint }
  /** 无参数；读取所属服务投影的控件，不读取业务配置文件。 */
  async list_controls() { return (await this.request()).value }
  /** key/value为界面字段和值，校验和持久化全部由主动服务执行。 */
  async save_setting(key, value) { return this.request({ key, value }) }
  /** body为空时只读，非空时单次提交；不自动重试写入。 */
  async request(body) {
    const { cfg, key } = this.endpoint()
    const client = new ServiceRpcClient({ base_url: cfg.baseURL, api_key: key, timeout_ms: 5000 }, 'proactive')
    const value = await client.request('/settings', AbortSignal.timeout(5000), body)
    if (value.ok !== true || (!body && !Array.isArray(value.value))) throw Error('主动设置协议无效')
    return value
  }
}
