/**
 * 记忆更新的"模型客户端"：本地 Gemma 或云端模型，二者可切换。
 *
 * 为什么需要可切换：本地 Gemma 免费、但要占约 5.3GB 显存（这张卡只有 8GB）。
 * 用户如果在跑游戏/训练，等显存空出来可能要等很久；而记忆更新**不是急事**，
 * 但也不能永远不做。所以给一条"直接用云端模型"的路：不占显存，立刻能跑。
 *
 * 本地与云端候选均交给 Models 服务；微信连接器不持有模型地址或 provider 凭据。
 *
 * @module dsh-webhook-weixin/memory-model
 */
/** 用哪个引擎做记忆更新。 */
export type MemoryEngine = 'gemma' | 'cloud';
/** 构造参数。 */
export interface MemoryModelOptions {
    readonly engine: MemoryEngine;
    /** 本地 Gemma 的模型名。 */
    readonly gemma_model?: string;
    /** 云端模型，写 `provider/model`（例如 `volcengine/doubao-seed-2-0-lite-260215`）。 */
    readonly cloud_model?: string;
    /** 备用云端模型，主模型失败时使用（provider/model）。 */
    readonly cloud_fallback?: string;
    /** Models 服务地址；默认由 ServiceCatalog 注入。 */
    readonly modelhub_url?: string;
    /** 单次调用超时（毫秒），默认 5 分钟（本地冷唤醒要 ~18s，云端可能更慢）。 */
    readonly timeout_ms?: number;
    /** 可注入 fetch，便于测试。 */
    readonly fetch_impl?: typeof fetch;
}
/** 记忆模型客户端。 */
export interface MemoryModel {
    /** 人类可读的引擎说明（写进探针/日志）。 */
    readonly label: string;
    /** 纯文本补全；`max_tokens` 可按需调整（摘要的分块小结只要几百 token）。 */
    complete(prompt: string, max_tokens?: number): Promise<string>;
    /** 图片一句话描述。 */
    describe_image(input: {
        data: Uint8Array;
        media_type: string;
    }): Promise<string>;
}
/**
 * 创建记忆模型客户端。
 *
 * @param options - 引擎选择与端点参数。
 */
export declare function create_memory_model(options: MemoryModelOptions): MemoryModel;
