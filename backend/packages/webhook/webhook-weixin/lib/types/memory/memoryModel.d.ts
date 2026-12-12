/** 功能：声明经 Models 服务访问本地和云端记忆模型的公开接口。 */
export type MemoryEngine = 'gemma' | 'cloud';
/** 构造参数；模型地址和凭据均由 Models 持有。 */
export interface MemoryModelOptions {
  readonly engine: MemoryEngine;
  readonly gemma_model?: string;
  readonly cloud_model?: string;
  readonly cloud_fallback?: string;
  readonly modelhub_url?: string;
  readonly timeout_ms?: number;
  readonly fetch_impl?: typeof fetch;
}
/** 记忆模型客户端。 */
export interface MemoryModel {
  readonly label: string;
  complete(prompt: string, max_tokens?: number): Promise<string>;
  describe_image(input: { data: Uint8Array; media_type: string }): Promise<string>;
}
/** options 为显式引擎及候选；返回统一模型客户端。 */
export declare function create_memory_model(options: MemoryModelOptions): MemoryModel;
