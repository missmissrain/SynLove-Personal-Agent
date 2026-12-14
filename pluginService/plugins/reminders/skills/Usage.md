# 提醒工具

通过公共 MCP 调用 `remind_add`、`remind_list`、`remind_reschedule`、`remind_delete`。
创建时 text 为非空正文；at（YYYY-MM-DD HH:MM）、dailyAt（HH:MM）、
inSeconds（1 至 31536000 的整数）必须且只能选一个。时间按服务所在本地时区解释。
调整时间时传入待触发提醒的 ID 和一种新时间规则，原正文与 ID 保留。取消时按 ID 删除。检查回执中的 `error` 和 `isError`。

工具发现不创建数据库；GUI 快照由插件仓储读取，前端不得开库。
Proactive 触发到期扫描，Channels 将通知写入 Facts 队列。入队失败时提醒保留待处理，等待下一次扫描。
