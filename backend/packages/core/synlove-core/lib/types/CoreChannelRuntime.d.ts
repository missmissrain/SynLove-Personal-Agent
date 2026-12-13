/** 功能：Core按Channels脱敏元数据动态装配会话适配器，平台连接不决定Core就绪。
 * 实现：仅重试登记源站；账号变更先释放旧适配器，Agent始终由Core共享宿主持有。
 * 注册参数：ctx/root为Core上下文及工程根；服务地址和内部鉴权来自统一服务目录。
 */
import type { Context } from '@deepseek-ai/cordis';
export declare class CoreChannelRuntime {
    private readonly ctx;
    private readonly root;
    private readonly controller;
    private readonly adapters;
    private timer;
    private pending;
    private closed;
    /** ctx/root为Core作用域与工作目录；构造不发网络请求或读取Channels私有文件。 */
    constructor(ctx: Context, root: string);
    /** name/item为平台及元数据；严格限制代理字段，不允许上游地址或机器人凭据。 */
    private adapter_config;
    /** 无参数；单轮读取、校验全部配置，再按平台独立替换，不并发启动同一适配器。 */
    private reconcile;
    /** 无参数；后台有界轮询同一登记入口，失败明确记录，绝不阻塞Core启动。 */
    start_runtime(): void;
    /** 无参数；取消等待并等待在途装配结束，逐一释放通道作用域，不释放共享Agent。 */
    close_runtime(): Promise<void>;
}
