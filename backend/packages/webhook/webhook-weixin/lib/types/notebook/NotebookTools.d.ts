/**
 * 记事簿查询工具：主人问“最近做了什么”或聊到查过的话题时，先查这里。
 * 参数：agent_ctx 为 agent 作用域，notebook 默认取共享实例。
 */
import type { Context } from '@deepseek-ai/cordis';
import { NotebookClient } from './NotebookClient.ts';
/**
 * 注册记事簿查询工具。
 *
 * @param agent_ctx - agent 自己的 ctx。
 * @param notebook - 记事簿存储，默认共享实例。
 */
export declare function register_notebook_tools(agent_ctx: Context, notebook?: NotebookClient): void;
