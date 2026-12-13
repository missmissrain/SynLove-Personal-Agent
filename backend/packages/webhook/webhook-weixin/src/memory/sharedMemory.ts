/**
 * 进程内共享的长期记忆套件（时间线 + 图谱）。
 *
 * Core装配同一远程客户端供各入口共享，所有持久写入均由memory服务执行。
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

/** next为Core创建的接口集合；仅登记远程客户端，不创建本地数据仓储。 */
export function set_shared_memory(next: SharedMemorySuite): void {
  suite = next
}

/** 无参数；取Core当前接口集合，尚未装配时为undefined。 */
export function get_shared_memory(): SharedMemorySuite | undefined {
  return suite
}
