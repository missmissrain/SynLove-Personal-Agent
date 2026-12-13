/** 功能：Core的QQ会话适配器，接收Channels持久入站并提交已生成的回复。
 * 实现：共享Agent及人格归Core；令牌、WebSocket、发送重试及出站队列归Channels，状态归Facts。
 * 注册参数：ctx为Core上下文，config为Channels脱敏账号、固定代理入口及Core模型/预设元数据。
 */
import type { Context } from '@deepseek-ai/cordis';
import z from '@deepseek-ai/schemastery';
/** Cordis function-plugin 名称。 */
export declare const name = "webhook-qq";
/** 依赖的 Harness 原生服务（缺任一则插件不激活，而不是等第一条消息才炸）。 */
export declare const inject: string[];
/** Core适配配置只消费Channels脱敏元数据，机器人AppSecret始终留在所属服务。 */
export interface Config {
    /** 机器人 AppID（开放平台管理端） */
    app_id: string;
    /** 兼容字段名，仅允许固定代理标记，不能传机器人AppSecret。 */
    client_secret: string;
    /** Agent 工作目录 */
    workspace_path: string;
    /** 模型 provider */
    provider: string;
    /** 模型 id */
    model: string;
    /** Agent 预设（挂哪些工具/人格） */
    agent_preset?: string;
    /** 接口基址 */
    base_url?: string;
    /** 订阅 intents 位图（默认 1<<25 群@+单聊） */
    intents?: number;
}
/** Schemastery 配置定义。 */
export declare const Config: z<Config>;
/** 注册 QQ 通道（生命周期跟随 Cordis effect）。 */
export declare function apply(ctx: Context, config: Config): void;
