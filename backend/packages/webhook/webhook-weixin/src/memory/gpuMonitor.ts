/**
 * 显存监视：Gemma 行动前先确认显卡是空闲的。
 *
 * 为什么需要：本地 Gemma（Q4_K_M + 视觉投影器 + 32k 上下文）醒来后要占约 5.3GB，
 * 而这张卡只有 8GB。如果用户正好在跑游戏/训练/另一个模型，硬启动会把两边都拖垮
 * （甚至 OOM）。后台任务**不急**（摘要在空闲时才跑），所以正确做法是
 * **等显存空出来再启动**，而不是抢。
 *
 * 判定读取 Models 服务的显存状态；无显卡数据时交给 ModelHub 的启动检查。
 *
 * @module dsh-webhook-weixin/gpu-monitor
 */

import { ServiceRpcClient } from '../../../../../../kernel/transport/ServiceRpcClient.ts'
import { service_config } from '../../../../../../kernel/registry/ServiceCatalog.ts'
import { probe } from '../../../../core/synlove-core/src/diagnostics/Probe.ts'

/** 显存快照。 */
export interface GpuMemory {
  readonly used_mb: number
  readonly total_mb: number
  readonly free_mb: number
}

/**
 * 读一次显存占用。
 *
 * @returns 快照；Models 明确报告无显卡数据时返回 undefined，服务失联时抛错。
 */
export async function gpu_memory(): Promise<GpuMemory | undefined> {
  try {
    const rpc = new ServiceRpcClient({ ...service_config('modelhub'), timeout_ms: 15_000 }, 'modelhub')
    const response = await rpc.get_json('/v1/gpu/status')
    const gpu = response.gpu as { ok?: boolean; devices?: Array<{ usedMiB?: number; freeMiB?: number; totalMiB?: number }> } | undefined
    if (gpu?.ok !== true || !Array.isArray(gpu.devices)) return undefined
    const first = gpu.devices[0]
    if (!first || !Number.isFinite(first.usedMiB) || !Number.isFinite(first.freeMiB) || !Number.isFinite(first.totalMiB))
      return undefined
    return { used_mb: first.usedMiB!, free_mb: first.freeMiB!, total_mb: first.totalMiB! }
  } catch (error) {
    throw new Error(`Models 显存状态不可用：${String(error)}`)
  }
}

/** 等待显存空闲的选项。 */
export interface WaitForVramOptions {
  /** 至少要有这么多空闲显存才认为"可以启动"（MB）。 */
  readonly min_free_mb?: number
  /** 最多等多久（毫秒），默认 10 分钟。 */
  readonly timeout_ms?: number
  /** 轮询间隔（毫秒），默认 30 秒。 */
  readonly poll_ms?: number
  /** 探针用标签。 */
  readonly label?: string
}

/**
 * 等到显存足够空闲；超时返回 false（调用方应放弃本轮，而不是硬上）。
 *
 * Models 明确报告没有显卡数据时返回 true，由 ModelHub 在启动时裁决。
 */
export async function wait_for_free_vram(options?: WaitForVramOptions): Promise<boolean> {
  const min_free_mb = options?.min_free_mb ?? 5_200
  const timeout_ms = options?.timeout_ms ?? 600_000
  const poll_ms = options?.poll_ms ?? 30_000
  const label = options?.label ?? 'gemma'

  if (min_free_mb <= 0) return true
  const deadline = Date.now() + timeout_ms
  let waited = false

  for (;;) {
    const memory = await gpu_memory()
    if (memory === undefined) {
      // 模型服务没有显卡数据时，由它的启动检查最终裁决。
      if (waited) probe('gpu', 'vram.wait_skipped', { label, reason: 'models_no_gpu_data' })
      return true
    }
    if (memory.free_mb >= min_free_mb) {
      if (waited) probe('gpu', 'vram.free_now', { label, free_mb: memory.free_mb })
      return true
    }
    if (Date.now() >= deadline) {
      probe('gpu', 'vram.wait_timeout', {
        label, free_mb: memory.free_mb, need_mb: min_free_mb, timeout_ms,
      })
      return false
    }
    if (!waited) {
      waited = true
      probe('gpu', 'vram.busy_wait', {
        label, free_mb: memory.free_mb, need_mb: min_free_mb, total_mb: memory.total_mb,
      })
    }
    await new Promise(resolve => setTimeout(resolve, Math.min(poll_ms, Math.max(0, deadline - Date.now()))))
  }
}
