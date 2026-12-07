# 编码插件

先确认 config/executionConfig.json 中服务端工作区别名与执行授权。
server_codex、server_opencode 的 run 只接受已配置别名，不能传任意路径。
默认禁止执行；Windows 只接受原生可执行文件。查询会话和统计仅支持 OpenCode。
Codex 当前入口不接受续会话；超时或失败必须显式报告，不能静默换设备后重放。
`start` 只提交一次异步任务并返回持久 `jobId`，`status` 沿用回执中的设备与引擎查询；`run` 保留同步兼容入口。终端任务统一由 `CodingJob(root, engine)` 执行，取消和补丁回传使用同一任务回执，不得因重试切换设备。
