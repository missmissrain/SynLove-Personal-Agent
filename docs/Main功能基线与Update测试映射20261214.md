# Main 功能基线与 Update 测试映射

## 审阅范围

- 基线分支：`main`，SHA `83061c1`，只读审阅。
- 实测分支：`update-20261130`，当前 SHA 以运行证据中的记录为准。
- 本文记录 main 的源码入口和能力边界，完整运行测试只在 update 执行。
- 外部平台、生产数据和不可逆动作均使用隔离替身或协议级验证，并在清单中标明等级。

## Main 能力清单

| Main 能力来源 | 主要入口 | Update 归属 | Update 测试域 |
|---|---|---|---|
| `backend/`、`prompts/`、`session` 相关代码 | Harness、主人格/子人格、会话、任务、提示词、工具编排 | Core | C、D、M |
| `microServices/McpAdapter.py`、`ServiceMcpBridge.py` | MCP 适配、服务桥接、工具调用 | Core + Plugins MCP | B、C、D、M |
| `plugins/crawl/` | 网页抓取 | Plugins/crawler | D、N2、M |
| `plugins/music/` | 酷狗点歌、媒体播放路由 | Plugins/music | D、G、K、N4、M |
| `plugins/windows/` | Windows 窗口、桌面操作 | Plugins/windows | D、G、N9、M |
| `reminders/` | 提醒与定时任务 | Plugins/reminders | D、K、N6、M |
| `newsDigest/` | 新闻采集、筛选、日报 | Plugins/news | D、N5、M |
| `videoDigest/` | 视频摘要 | Plugins/video | D、N7、M |
| `memory/`、`selfMemory/` | 时间线、知识图谱、长期记忆 | Plugins/memory | D、N3、M |
| `voice/`、`voiceRouting/` | 语音接入、ASR、TTS、音频路由、投递 | Channels + Models | E、G、H、J、K |
| `channels/`、`qqState/`、`state/` | 微信、QQ、消息网关、出站状态 | Channels + Facts | E、F、K |
| `remoteControl/TerminalServerRuntime.py`、`remoteControl/` | shell、截图、控件树、模拟输入、设备代理 | Terminal & Relay | G、J、K |
| `remoteControl/` 与独立终端仓库的设备能力 | 文件上传下载、断点、校验及安卓 OTA | Terminal & Relay | G、J、Q5 |
| `facts/`、`observation/` | 设备在线、在场、观察评分、事实状态 | Facts | B、F、J、L |
| `presenceAgent/`、`profilePresence/`、`presenceState/` | 画像与设备/位置推理 | Proactive | I、O、P |
| `screenInitiative/` | 屏幕观察、主动搭话、开口预算 | Proactive + Channels | I、O、P |
| `iteration/`、`maintenance/`、`rehearsal/`、`skills/` | 自迭代、夜间维护、预演、技能评审沉淀 | Proactive + Plugins/memory | I、L、O |
| `kwsTraining/` | KWS 离线训练工具 | Models 离线工具 | E、H、O |
| `console/` | 服务器控制台 | Console GUI | J、L |
| Live2D/安卓相关测试与页面入口 | 动作、桌面、媒体、电量/Wi-Fi/天气、旋转 | Android GUI | J、Q5 |
| `bootstrap.py`、`installer/BootstrapManager.py`、`start_stack.py` | 安装自检、依赖装配、整栈启动与停止 | 安装与运维入口 | A、L |
| `gemma/`、`services/breezeTtsService.py`、`services/whisperService.py`、`scripts/runStreamingAsr.py` | LLM、TTS、ASR 服务及流式推理 | Models | H、K、Q3 |
| `services/LogBus.py`、`services/ServiceRegistry.py`、`services/ProcessLaunch.py` | 日志、服务目录与进程管理 | Kernel | B、L、Q6 |
| `plugins/PluginRegistry.py`、`scripts/runPluginService.py` | 插件目录、启停和公共入口 | Plugins | D、N |

## 归属与边界核对

- Core 只拥有会话、轮次、提示词和工具编排，设备、事实、记忆通过服务接口访问。
- Plugins 统一位于 `pluginService/plugins/<name>/`，统一经 MCP 注册、发现和调用，插件之间不互相 import。
- Channels 负责接入、路由、文本分段、情绪提示词和投递，主动决策由 Proactive 产生。
- Terminal & Relay 拥有设备清单、指令、文件和 OTA，设备指令统一走 `kernel/terminal/TerminalGateway`。
- Models 拥有模型路由、生命周期、显存和凭据，业务层不直接加载模型。
- Facts 拥有在线、租约、在场和内部状态结论，其他服务不自行写结论。
- Proactive 负责无外部触发的推理和行动，投递统一走 Channels。
- 两个 GUI 只调 HTTP 或终端接口，不直接读库、起进程或读取服务日志。

## 覆盖判定

- 清单 A–Q 是 update 的执行范围。主仓基线只读取源码，独立终端和安卓能力按各自入口及实机证据登记。
- 每个插件至少需要 MCP action、成功路径、参数校验、失败传播和跨服务调用证据。
- 音乐播放与终端推送属于真实任务闭环，至少要有隔离终端协议测试，不能只用插件单元测试代替。
- 主动能力至少覆盖在场推理、监听目标、屏幕观察、排期/提醒、主动投递和技能沉淀。
- 若某项只有源码映射而没有 update 运行证据，最终报告必须列为“未覆盖”。

## 审阅结果

- Main 的旧目录和入口已完成只读盘点，未对 main 执行完整测试。
- Update 的 183 项清单承担完整实测，运行证据统一放在 `runtime/FullTestUpdate20261214-*`。
- 最终报告需要分别给出通过、失败、跳过和未覆盖，不允许将 main 的历史测试结果当作 update 证据。
