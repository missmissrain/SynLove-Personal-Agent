/**
 * Harness 微信插件入口：iLink 协议、入站/出站协调器、状态存储与生命周期。
 *
 * 重构后的分层（设计文档 §3.1）：
 *   transport/    只拉取与规范化
 *   coordination/ 入站幂等路由 + 出站 durable outbox
 *   state/        SQLite 唯一状态源（delivery/outbox/route/cursor/turn_context/lease）
 *   lifecycle/    原子 lease 与 OpenClaw 隔离
 *   reply/        仅文本聚合（无发送语义）
 *   Agent、任务、通用记忆工具归Core，本包不再导出其兼容入口。
 */
export * from '../../../../../../kernel/channels/WeixinProtocol.ts';
export * from './api/ilinkClient.ts';
export * from './media/mediaTranscoder.ts';
export * from './message/messageNormalizer.ts';
export * from './types/domain.ts';
export * from './state/statePort.ts';
export * from './state/turnContextStore.ts';
export * from './transport/weixinIngress.ts';
export * from './coordination/inboundCoordinator.ts';
export * from './coordination/outboundCoordinator.ts';
export * from './lifecycle/consumerLease.ts';
export * from './reply/replyAggregator.ts';
export * from './runtime/weixinConnector.ts';
export * from './plugin.ts';
