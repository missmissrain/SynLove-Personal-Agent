<p align="center">

  <img src="docs/art/icon.png" width="112" alt="欣爱">
</p>

## 集中重构当前进度（2026-12-13）

Core的34份通用任务/会话/工具源码已迁入唯一Core实现，旧源码和发布入口同步退役。统一回归：双环境主仓各773项（各1跳过）、单列各24项、Node各207项、Models各64项、PC各128项（各1跳过）；前批Android Debug/Release各42项实际执行，最新生命周期修复各45项及页面17项通过。真实宿主、Facts依赖恢复、源码版本回退及分域状态恢复已落档，94份TS/64份Java访问点审查完成。当前[主清单](docs/重构工作清单.md)仅R04物理反向横屏传感器门槛未核销：68/2.2.30已完成VPS传包、系统安装确认与installed回执、前台保护及息屏恢复；两横屏实机布局通过，但270度使用临时系统覆盖，不计作物理传感器通过。见[最新生命周期证据](docs/证据/安卓OTA生命周期修复验收20261213.json)及[此前全量回读](docs/证据/安卓VPS大包续传与全量回读验收20261213.json)。生产main保持83061c1，未部署；不宣称全部实机或生产已完成。



<h1 align="center">欣爱 · SynLove</h1>

<p align="center"><b>心合万象，爱有回响</b></p>

<p align="center">v4.6 · 本地优先的私人智能体</p>

<p align="center">
  <img src="docs/art/character.png" width="300" alt="欣爱立绘">
</p>

欣爱是跑在自己机器上的私人智能体：她有自己的声音、判断与记忆，通过微信、QQ 和语音与你相处，
也能调度家里的电脑、手机与模型服务。

代码按职责分库、分服务：每个能力只有一处实现、一个出口，其他服务只通过 HTTP / MCP 访问。

> 设计基线：`系统设计说明.md`（设计哲学、服务目录、领域模型、单一事实源登记、改造路线）。

---

## 本版更新（2026-11-29）

| 变更 | 说明 |
|---|---|
| 文件双工直连流式 | `file.stream` 通道（RFC6455）替代 16KB 分块命令；2MiB 上传 0.18–0.46s，此前 600s 级 |
| 安卓 OTA 中继直推 | 安装包经中继写进手机缓存再安装，不依赖公网端口；173MB 实测 93.6s |
| 断点续传 | 上传固定 `uploadId`，断线后从 `staged` 字节继续，最多 8 次 |
| 服务器本机设备 | 服务器自身作为终端，在宿主进程内直读直写，不靠客户端心跳 |
| 能力边界文档 | `docs/能力边界与微服务划分.md`：分层、能力矩阵、文件流三层、单一事实源 |
| 主动播报修复 | `ProactiveDelivery` 与 `NotebookNudge` 串行接线，QQ 队列真实投递 |

---

## 微服务边界

当前开发架构采用**7个业务服务 + 2个GUI服务**。`update-20261130`持续迁移；下面是归属约束，不表示生产已切换。最新验证与剩余任务见[重构清单](docs/重构工作清单.md)和[交接](docs/重构交接.md)。

| 服务 | 端口 | 职责 | 不做什么 |
|---|---|---|---|
| Core | Harness 3080；控制与会话入口以ServiceCatalog为准 | Harness、人格、会话轮次、提示词与工具编排 | 不直接开其他服务数据库 |
| Plugins | 8830 | 记忆、抓取、新闻、视频、提醒、编码、音乐、天气、窗口 | 插件统一MCP，不反向调用人格或互相导入 |
| Channels | 8805 / 8812，同进程 | 微信/QQ/语音接入投递，语音分段、声线身份和情绪提示词 | 不做在场或投递偏好决策，不持有合成模型 |
| Terminal & Relay | 17864 / 17866 / VPS 443 | 设备清单、指令、文件、更新、shell/GUI和Hub | 不拥有在线/租约结论；设备代理留设备仓 |
| Models | 8810及模型目录端口 | provider路由、故障转移、密钥、GPU及模型生命周期 | 业务侧不得自行加载模型或留凭据副本 |
| Facts | 8802 | 在场、监听、设备在线/租约、通道状态与内部state | 不写设备清单，不推断画像或直接投递 |
| Proactive | 8820 | 推断、主动投递决策、调度、预演、维护和技能沉淀 | 画像存储走memory，结论写Facts，投递走Channels |
| Console GUI | 3082 | 服务器控制台，HTTP访问所属服务 | 不读业务库、日志或启动业务进程 |
| Android GUI | 手机桌面 | HTTP访问设备内能力端，跨机走VPS | 不混入终端执行、天气业务或业务数据库 |

HTTP只走`kernel/transport`，SQL只走`kernel/storage`与所属服务仓储，进程生命周期走`ProcessManager`，设备指令走`TerminalGateway`，端口只读`ServiceCatalog`。公共封装不授予跨服务开库权限。

主人格只负责接待、回答、唤起任务和基础聊天；执行交给子人格。工具能力由 MCP 工具自身的描述与参数约束，
不在提示词里写死调用链。

---

## 设备集群

| 终端 | 平台 | shell | 文件双工 | 说明 |
|---|---|---|---|---|
| 天选笔记本 | Windows | ✓ | ✓ 流式 | 开发机兼终端 |
| 大黄蜂工作机 | Windows | ✓ | ✓ 流式 | 第二台常驻 PC |
| 服务器 | Windows | ✓ | ✓ 宿主直读 | 进程内 `ServerLocalDevice` |
| 索尼手机 | Android 13 | ✓ 应用权限 | ✓ 流式 | 已知安装63/2.2.25；67/2.2.29候选未安装，当前离线，root未声明 |

- 指令：幂等 ID、状态机、真实回执，不重放写操作；
- 文件：`file.stream` 双向直连，1MiB 写窗口 / 4MiB 读窗口，SHA-256 校验，断点续传；
- 更新：安装包经中继推到手机缓存，前台自动弹系统安装器，后台留通知；
- 语音信箱：设备离线暂存，上线投递；
- 远控按设备能力表授权，未声明能力的指令直接拒绝。

---

## 文件流的三层

```
调度层  terminalService/TerminalArtifacts.py  选设备、算摘要、重试与续传
传输层  terminalService/fileTransfer/StreamFileClient.py  WS 帧、偏移写、commit 校验
语义层  StreamFileExecutor / AndroidFileTransfer  路径白名单、暂存、原子替换
```

单一事实源：设备清单在 `runtime/server/devices.sqlite`，文件能力由终端声明，
服务端不缓存第二份能力副本。

---

## 功能全景

- **三通道**：微信（iLink）、QQ 官方机器人、语音；主动消息走 QQ 队列，微信受会话窗口限制。
- **语音**：KWS 唤醒、流式 ASR、固定声线 TTS（int8 混合加载）、按句分段、播放前复核。
- **在场**：设备状态、地点、日程、屏幕观察，模型判定 + 规则兜底，输出唯一结论。
- **记忆**：时间线、知识图谱、人物画像、会话持久化，重启不丢上下文。
- **技能与自迭代**：预演与沉淀分离；夜间维护；`forks/xinai` 内修改、评审后合回。
- **模型**：多 provider 路由与故障转移；ModelHub 统一显存预算与加载协调。
- **生活**：音乐点播、音视频/图片队列、日报新闻、视频摘要、提醒待办。
- **运维**：18 个服务探活与冷却拉起、失败写盘、可复现诊断、版本备份。

---

## 系统组成

| 库 | 职责 | 端口 |
|---|---|---|
| `personal-agent`（本库） | 人格编排、渠道网关、事实、自迭代、插件、语音路由、远控 | 8790 / 8802 / 8805 / 8812 / 8820 / 8830 / 3080 / 3081 / 17864 |
| `SynLove-Backend-Service` | ModelHub、TTS、ASR、LLM、业务运行时、relayNode、fleet | 8810 / 7862 / 8081 / 8080 / 8791 |
| `SynLove-Terminal-PC` | PC 终端：命令、音频、KWS、文件、中继 | 17863 |
| `SynLove-Android-Terminal` | 安卓终端（2.2.24） | — |
| `terminalService/relayHub` | 终端与中继服务的 VPS Hub；模型与业务 Node 分属 Models 和 Plugins | 443 |

## 快速开始

```bash
# 1. 依赖（Python 3.12）
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt

# 2. 配置：真实文件在部署根 models/config/
#    modelConfig.json / serviceConfig.json / secrets.json

# 3. 启动
.venv\Scripts\python.exe start_stack.py
```

启动后：

- `http://127.0.0.1:3080` Harness（会话与工具）
- `http://127.0.0.1:8802/health` 事实服务
- `http://127.0.0.1:8805/health` 消息网关
- `http://127.0.0.1:8820/health` 自迭代服务
- `http://127.0.0.1:8830/mcp` 插件工具与技能目录

推送安卓更新：

```bat
.venv\Scripts\python.exe -X utf8 tools\PushAndroidUpdate.py
```

## 目录结构

```
personal-agent/
├── coreService/         Core应用与会话/任务仓储，Harness源码在backend/
├── channels/            三通道消息网关与发送器
├── facts/               事实及内部state唯一服务入口（8802）
├── terminalService/     终端管理、文件、更新与relayHub唯一服务端实现
├── proactive/           主动宿主、在场推断、排期与投递决策（8820）
├── maintenance/ 等      主动服务所属维护、预演、技能与研究模块
├── pluginService/       service/mcp、service/skills及plugins/<name>源码
├── kernel/              通讯、存储、进程、登记、终端与共享设备执行实现
├── services/            跨服务客户端；Models宿主与GPU实现归backend-service
├── console/             独立控制台前端与HTTP转发（3082）
├── tools/               ApplyIteration、PushAndroidUpdate、体检工具
├── verification/        全能力自检与探针
├── docs/                架构、能力边界、协议、评估
└── tests/               单元与集成测试
```

## 设计原则

1. **唯一事实源**：在场、监听、设备清单各一个出口，其他服务只读。
2. **不降级**：依赖不可用就报错写盘，不静默换路径、换模型、换设备。
3. **相对路径**：库内不写盘符，入口按自身位置解析根目录。
4. **库即边界**：跨库只走 HTTP / MCP / 明确公共模块。
5. **脱敏**：密钥、令牌、私钥不进仓库，日志不写正文。
6. **可续传**：长任务、大文件都按可中断设计，重试幂等。

## 测试与自检

完整TS源码检查与微信发布声明构建使用工程内锁定的TypeScript和真实依赖：

```bash
cd backend
npm ci --ignore-scripts
npm run typecheck
npm run build:declarations
```

`typecheck`纳入全部83份跟踪TS源码；构建入口备份原声明并只发布本次编译生成的文件。20个上游包的真实声明及许可来源记录在`config/HarnessTypePackages.json`，缺件可由`tools/RestoreHarnessTypes.py`核对归档摘要与包版本后补齐，保留本地扩展。原全仓类型错误已在本机和隔离服务器关闭；其余架构与实机待办仍见重构清单。

```bash
python -m unittest discover -s tests -p "*Tests.py"
python -X utf8 tools/ApplyIteration.py --list
```

全能力自检覆盖 39 项（四终端 shell、文件双工、语音往返、人格回复、OTA 检查），
结果写入 `runtime/verification/latest.json`。

## 版本

- **v4.6**：文件流直连、OTA 中继直推、断点续传、服务器本机设备、能力边界文档
- v4.5：四终端在线、双工文件、主动播报接线
- v3.0：结构重构、库拆分、配置/数据/技能分层
- v2.x：功能扩张期（三通道、语音、在场、设备）

## 许可

个人项目，仅供学习与自用。第三方组件遵循各自许可证。
