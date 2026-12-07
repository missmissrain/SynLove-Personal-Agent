# 编码插件

先确认 config/executionConfig.json 中服务端工作区别名与执行授权。
server_codex、server_opencode 的 run 只接受已配置别名，不能传任意路径。
默认禁止执行；Windows 只接受原生可执行文件。查询会话和统计仅支持 OpenCode。
Codex 当前入口不接受续会话；超时或失败必须显式报告，不能静默换设备后重放。
本入口为同步工具；终端的 jobId、取消与补丁回传协议尚待统一，不能宣称已经接入。
