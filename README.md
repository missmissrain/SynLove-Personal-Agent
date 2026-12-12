<p align="center">
  <img src="docs/art/icon.png" width="112" alt="欣爱">
</p>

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

| 服务 | 端口 | 职责 | 不做什么 |
|---|---|---|---|
| 消息网关 | 8805 | 微信 / QQ / test 通道收发、会话与来源登记 | 不碰设备、不写事实 |
| 语音 | 8812 | 唤醒、流式 ASR、TTS、播放路由 | 属于消息微服务，不独立占库 |
| 事实层 | 8802 | 在场、监听、设备状态、服务探活 | 不承载通道状态 |
| 自迭代 | 8820 | 预演、技能沉淀、维护、图谱与时间线、定时任务 | 不在请求链路上做长任务 |
| 插件 | 8830 | 音乐、桌面、爬虫等工具能力 | 不持有主循环，不反向调用人格 |
| 终端管理 | 17864 | 设备清单、指令队列、语音信箱、播放路由 | 不做业务判断 |
| 控制台 | 3080 / 3081 | Harness 会话、桌面 GUI | 不直接操作终端私有状态 |

主人格只负责接待、回答、唤起任务和基础聊天；执行交给子人格。工具能力由 MCP 工具自身的描述与参数约束，
不在提示词里写死调用链。

---

## 设备集群

| 终端 | 平台 | shell | 文件双工 | 说明 |
|---|---|---|---|---|
| 天选笔记本 | Windows | ✓ | ✓ 流式 | 开发机兼终端 |
| 大黄蜂工作机 | Windows | ✓ | ✓ 流式 | 第二台常驻 PC |
| 服务器 | Windows | ✓ | ✓ 宿主直读 | 进程内 `ServerLocalDevice` |
| 索尼手机 | Android 13 | ✓ | ✓ 流式 | 2.2.24，桌面 + 全能力 |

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
├── channels/            三通道消息网关与发送器
├── facts/               在场、监听、设备状态采集（8802）
├── voice/ voiceRouting/ 语音回合、TTS、播放与监听路由
├── presenceState/       设备与地点状态采集
├── screenInitiative/    屏幕观察与主动搭话
├── remoteControl/       终端管理运行时（17864）
├── iteration/           自迭代调度：预演、技能、维护、记忆更新（8820）
├── maintenance/         夜间维护、源码校验、Codex/OpenCode 调度
├── plugins/             工具插件（音乐 / 桌面 / 爬虫，8830）
├── microServices/       服务宿主与生命周期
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
