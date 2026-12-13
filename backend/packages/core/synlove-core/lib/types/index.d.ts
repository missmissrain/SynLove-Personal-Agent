/** 功能：Core通用会话与语音入口的装配声明，不注册新的业务服务或平台连接。
 * 注册参数：config.root为主工程根；公共模型及服务地址由ServiceCatalog注入。
 */
import type { Context } from '@deepseek-ai/cordis';
export declare const name = "synlove-core-conversation";
export declare const inject: string[];
/** ctx/config为Core依赖和根目录；只由Core生命周期持有一个通用运行时。 */
export declare function apply(ctx: Context, config: {
    root: string;
}): void;
export * from './session/HarnessSessionHost.ts';
export * from './agentTasks/TaskRuntime.ts';
