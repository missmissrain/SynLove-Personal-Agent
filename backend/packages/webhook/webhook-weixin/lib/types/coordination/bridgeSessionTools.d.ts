/**
 * 功能：向微信人格提供 Codex 与 OpenCode 会话目录及聊天记录。
 * 实现：只通过 coding 插件读取所有者数据；本文件负责工具注册和展示。
 * 注册参数：agent_ctx 为 Cordis 上下文；client 为可注入插件客户端。
 */
import type { Context } from '@deepseek-ai/cordis';
import { CodingPluginClient } from '../../../../../../../kernel/transport/CodingPluginClient.ts';
/** agent_ctx 为模型工具容器；client 可替换为隔离插件客户端。 */
export declare function register_bridge_session_tools(agent_ctx: Context, client?: CodingPluginClient): void;
