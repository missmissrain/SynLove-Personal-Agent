# TerminalRelay Hub

本目录是 SynLove 终端与中继服务的 VPS Hub 部署模块。Hub 负责长连接、设备节点登记、能力路由、任务队列和文件帧透传。VPS 只运行 `dist/tools/startHub.js`。

`dist/` 中的 CommonJS 是旧 Relay 仓库唯一保存下来的可维护源码；原 TypeScript 源码不存在。`deploy/CheckRuntime.mjs` 负责解析检查，`deploy/pack.mjs` 生成只含 Hub 的部署包。模型 Node 由 Models 持有，业务 Node 由 Plugins 与 TerminalRelay 的受管入口持有，旧通用 Node 不再部署。

在本目录运行 `npm ci`、`npm run build`、`npm test` 和 `npm run pack`。`tests/RelayHubFlow.test.cjs` 使用随机回环端口检验真实握手、派单、鉴权和附件双向传输。真实令牌、证书和服务地址只由 VPS 私有环境与配置提供，`config/hub.json` 是回环地址的开发模板。公网监听要求至少 32 字符的独立令牌以及 TLS 证书和私钥。生产服务目录 `/opt/synlove-relay` 和 systemd 单元名称保持现有部署协议；上线前先在服务器独立测试目录验收，再切换 Hub 包。

旧独立 Relay 仓库 `update-20261130` 的迁移前源码已归档于主仓忽略目录 `备份/RelayHubMigrationv1.0`。生产目录和当前运行的 VPS Hub 未在本次编码阶段修改。
