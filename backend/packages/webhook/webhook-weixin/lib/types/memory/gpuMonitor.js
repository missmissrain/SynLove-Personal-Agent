import { ServiceRpcClient } from '../../../../../../../kernel/transport/ServiceRpcClient.js';
import { service_config } from '../../../../../../../kernel/registry/ServiceCatalog.js';
import { probe } from '../../../../../core/synlove-core/lib/types/diagnostics/Probe.js';
export async function gpu_memory() {
    try {
        const rpc = new ServiceRpcClient({
            ...service_config('modelhub'),
            timeout_ms: 15_000
        }, 'modelhub');
        const response = await rpc.get_json('/v1/gpu/status');
        const gpu = response.gpu;
        if (gpu?.ok !== true || !Array.isArray(gpu.devices)) return undefined;
        const first = gpu.devices[0];
        if (!first || !Number.isFinite(first.usedMiB) || !Number.isFinite(first.freeMiB) || !Number.isFinite(first.totalMiB)) return undefined;
        return {
            used_mb: first.usedMiB,
            free_mb: first.freeMiB,
            total_mb: first.totalMiB
        };
    } catch (error) {
        throw new Error(`Models 显存状态不可用：${String(error)}`);
    }
}
export async function wait_for_free_vram(options) {
    const min_free_mb = options?.min_free_mb ?? 5_200;
    const timeout_ms = options?.timeout_ms ?? 600_000;
    const poll_ms = options?.poll_ms ?? 30_000;
    const label = options?.label ?? 'gemma';
    if (min_free_mb <= 0) return true;
    const deadline = Date.now() + timeout_ms;
    let waited = false;
    for(;;){
        const memory = await gpu_memory();
        if (memory === undefined) {
            if (waited) probe('gpu', 'vram.wait_skipped', {
                label,
                reason: 'models_no_gpu_data'
            });
            return true;
        }
        if (memory.free_mb >= min_free_mb) {
            if (waited) probe('gpu', 'vram.free_now', {
                label,
                free_mb: memory.free_mb
            });
            return true;
        }
        if (Date.now() >= deadline) {
            probe('gpu', 'vram.wait_timeout', {
                label,
                free_mb: memory.free_mb,
                need_mb: min_free_mb,
                timeout_ms
            });
            return false;
        }
        if (!waited) {
            waited = true;
            probe('gpu', 'vram.busy_wait', {
                label,
                free_mb: memory.free_mb,
                need_mb: min_free_mb,
                total_mb: memory.total_mb
            });
        }
        await new Promise((resolve)=>setTimeout(resolve, Math.min(poll_ms, Math.max(0, deadline - Date.now()))));
    }
}
