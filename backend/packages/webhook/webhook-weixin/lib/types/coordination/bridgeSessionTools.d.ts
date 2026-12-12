/** 功能：微信编码会话工具的公开类型；会话数据来自 coding 插件。 */
import type { Context } from '@deepseek-ai/cordis';
import { CodingPluginClient } from '../../../../../../../kernel/transport/CodingPluginClient.js';
/** agent_ctx 为模型工具容器；client 可注入隔离插件客户端。 */
export declare function register_bridge_session_tools(agent_ctx: Context, client?: CodingPluginClient): void;
