# 提醒工具

通过公共 MCP 调用 remind_add、remind_list、remind_delete。
创建时 text 为非空正文；at（YYYY-MM-DD HH:MM）、dailyAt（HH:MM）、
inSeconds（1 至 31536000 的整数）必须且只能选一个。时间按服务所在本地时区解释。
查看结果中的 ID 用于删除；参数或业务失败必须检查 error / isError。

工具发现不创建数据库；GUI 快照由插件仓储读取，前端不得开库。
当前只完成 CRUD 与快照迁移。到期触发还走原服务调度与投递链路，
不承诺严格恰好一次或离线必达；失败提醒保留待处理，调度与通道统一另项验收。
