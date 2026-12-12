# 新闻摘要（newsDigest）

每天抓一次新闻 + 热搜 → 去重 → 模型服务筛选改写 → Channels持久入队。

## 一图流

```
本机 RSSHub :1200（/chinanews）        无浏览器，HTTP 拉 RSS
        ↓
pluginService/plugins/news/sources/HotSource.py   微博热搜 + B站热搜（公开 API）
                                       + 知乎/36氪/酷安热榜（RSSHub）
        ↓
pluginService/plugins/news/store/NewsStore.py    SQLite 去重（runtime/newsDigest.db）
        ↓ 新出现的条目
pluginService/plugins/news/filter/GemmaFilter.py llama-server :8080（gemma-4-E4B）
        ↓
channels/GatewayService.py            持久入队，Facts保存状态，通道统一选择目标并投递
        ↓
runtime/news-digest.log                每次运行都有记录
```

RSSHub和公开API源不需要浏览器。配置列表页源时，news通过插件服务的`crawler_render` MCP取得链接；浏览器和网络隔离只在crawler实现。新闻不再依赖Node新闻脚本、个人profile或源码目录中的中间文件。

## 怎么用

| 场景 | 命令 |
|---|---|
| 手动跑一次 | `newsDigest\runDigest.cmd`（前台显示插件服务回执） |
| 只生成不推送 | `newsDigest\runDigest.cmd --dry-run` |
| 临时多抓一些 | `newsDigest\runDigest.cmd --limit=80` |
| 每日计划 | 通过 `digest_schedule` 或 `news_schedule` 查询、设置，由新闻服务调度 |

两个命令脚本现在都调用 `microServices.ServiceCli digest`，由公共插件 MCP 转给新闻插件执行。旧计划任务需先经过 `tools/ServiceControl.py migrate --apply` 迁移并停用，再启用主动服务每日调度。

## 配置

`newsDigest/config/newsDigest.json`

- `interest`：关注画像（决定挑哪几条），改这里即可换口味；
- `maxItems` / `maxChars`：一条消息写几条、多少字；
- `sources`：列表页地址与抓取条数（默认中国新闻网滚动新闻，免登录）；
- `push.channel` / `push.enabled`：是否提交结果；QQ账号和投递策略由通道服务管理；
- `browser.timeoutSeconds`：调用公共渲染MCP的超时，默认120秒。移除旧`node`、`extractorScript`、`profileDir`配置；浏览器源遇到这些旧配置会明确报错，RSS源不受影响。
- 插件服务地址由ServiceCatalog的`plugins`提供，默认回环8830；运行已有`scripts/runPluginService.py`入口。浏览器能力需要已有Playwright与浏览器程序，依赖缺失明确失败，不回退执行旧脚本。
- 插件服务端与客户端共用服务目录地址；旧`config/plugins.json`只保留插件覆盖设置，监听`host`/`port`应迁入服务目录，重复监听配置会明确拒绝。

## 已知行为

- Gemma 空闲 120 秒会卸载模型（`--sleep-idle-seconds`，为了不长期占显存），
  **每天第一次跑要多等约 30 秒**，之后 1~3 秒；
- 没有新链接时**不推送**（避免重复打扰）；
- 结果持久入队后才登记新闻；入队不代表QQ已送达。网络失败保留重试机会，平台策略归通道服务。
