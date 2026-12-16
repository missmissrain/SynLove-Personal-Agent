# 编码插件

先确认 config/executionConfig.json 中服务端工作区别名与执行授权。
server_codex、server_opencode 的 run 只接受已配置别名，不能传任意路径。
默认禁止执行；Windows 只接受原生可执行文件。Codex 可列会话并用 resume 续会话。
OpenCode 可列会话、查询统计及导出；续会话须先在工作区核对完整 ID，再 attach 服务并 fork。
OpenCode v2 服务启用密码时，从插件服务的私有进程环境注入 `OPENCODE_PASSWORD`。
模型选择由调用方明确传入；切到需要用户授权的模型前，由调用方取得授权。
超时或失败必须显式报告，不能静默换设备后重放。start/status/cancel 使用持久 jobId，run/resume 为同步调用。
微信命令桥使用 interactive_start/interactive_status/interactive_cancel；请求中自带稳定 jobId，重复提交只查询原任务。插件服务重启后未确认任务进入 unknown，必须人工核查原任务，不得自动重放。
# 会话查询

`sessions` 返回 Codex 或 OpenCode 最近的会话目录；`messages` 需要 `sessionId`，返回唯一匹配会话的聊天消息。两项均由 coding 插件只读所属工具数据库和日志，通道不得直接打开这些文件。服务不可用时应向调用方返回明确错误。
