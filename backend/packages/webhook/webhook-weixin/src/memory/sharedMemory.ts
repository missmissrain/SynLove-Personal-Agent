/**
 * 进程内共享的长期记忆套件（时间线 + 图谱）。
 *
 * 微信连接器共享同一远程客户端给QQ，所有持久写入均由memory服务执行。
 * Harness只持有接口，不创建时间线/图谱文件仓储；摘要与图谱调度归属另按主动服务清单迁移。
 *
 * @module dsh-webhook-weixin/shared-memory
 */

import type { MemoryRemoteClient } from './memoryRemoteClient.ts'

/** 共享给其它通道的记忆套件。 */
export interface SharedMemorySuite {
  readonly timeline: MemoryRemoteClient
  readonly graph: MemoryRemoteClient
}

let suite: SharedMemorySuite | undefined

/** 微信连接器构造完成后注册（幂等，后写覆盖）。 */
export function set_shared_memory(next: SharedMemorySuite): void {
  suite = next
}

/** 取当前共享套件；微信连接器尚未就绪时为 undefined。 */
export function get_shared_memory(): SharedMemorySuite | undefined {
  return suite
}
