# 新闻插件

`news_schedule` 管理每日计划，`news_run` 执行一次采集与摘要。
旧摘要服务继续提供 `digest_schedule`、`digest_run`，同样调用本插件。
`dry_run=true` 仍会运行采集和筛选，但不会发送 QQ。隔离测试使用假的采集和模型服务。
