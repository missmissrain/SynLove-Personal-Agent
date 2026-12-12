# 酷狗音乐控制（KuGouMusicApi + 点播）

使用 `KuGouMusicApi` 搜索和解析曲目，通过 SynLove-Terminal-Connection 在指定设备播放。服务器维护曲目队列，终端维护播放器进程与音频设备。

## 服务器控制指定电脑播放

酷狗解析与扬声器可以分处两台设备。服务器运行音乐 MCP，被控电脑安装 SynLove-Terminal-Connection 客户端，通过 VPS 的签名终端协议接收播放操作，不需要运行 SynLove 主程序或 GUI。

将 `pluginService/plugins/music/config/Playback.example.json` 复制为私有 `config/musicPlayback.json`，配置：

| 字段 | 含义 |
| --- | --- |
| `mode` | 兼容已有配置；实际播放统一通过终端接口 |
| `target` | 设备管理或 `terminal_devices` 返回的已配对设备 ID |
| `transport` | 使用 `terminal`，通过主程序私有桥接配置访问终端管理器 |
| `volume` | 播放音量，0至100，默认35 |

未填写 `target` 时选择在线且具备音乐播放能力的终端，排除服务器。终端配置缺失时搜歌和登录工具仍可加载，播放控制明确返回失败。私有配置不提交仓库，修改后需重新加载插件服务。

服务器仍负责歌单和逐首取地址，本机接收器统一维护播放器进程及实际播放状态。控制使用播放ID核对归属；目标离线明确失败，不自动在服务器出声。音乐MCP会等待本机音频时钟前进再报告正在播放；超时提示先查状态，避免重复点播。

长歌单自动连播需要服务器音乐MCP保持运行；服务器MCP退出不会自动终止本机已开始的歌曲，但后续逐首解析不会继续。电脑未登录、关机或休眠时不保证播放。接入细节及默认回环端口见远控仓库说明。

## 目录

```
pluginService/plugins/music/
├── config/Kugou.json       # API 端口、音质、限速、缓存、冷却
├── config/Auth.example.json # 登录凭据模板（token/userid/mid）
├── config/Playback.example.json # 播放目标配置模板
└── README.md
```

实际 API 客户端、播放队列及登录助手位于本插件目录。上游 `KuGouMusicApi` 和私有登录数据继续使用 `Kugou.json` 中显式登记的路径；部署时需要保证这些路径存在。MCP 工具通过 `pluginService/service/PluginMcpBridge.py kugou` 接入。

## 安装上游 API

```bat
cd plugins\music\kugou
git clone https://github.com/MakcRe/KuGouMusicApi.git
cd KuGouMusicApi
npm install
```

播放设备需要 `ffplay`（FFmpeg 提供），在终端仓库的私有配置中设置可执行路径或加入该设备的 `PATH`。音乐MCP所在服务器不需要音频设备。

## 启动

API 由 `KugouApi.ensure_server()` 懒启动（第一次调用工具时自动拉起，端口 3001）。
手动启动：

```bat
cd kugou\KuGouMusicApi
set PORT=3001
set HOST=127.0.0.1
node app.js
```

## 登录（一次性）

VIP/付费歌需要登录才能取到播放地址；音乐包账号（is_vip=0）同样可用。运行：

```bat
python pluginService\plugins\music\tools\KugouLogin.py --qr
```

二维码保存到 `runtime\kugou-login-qr.png`，用酷狗 App 扫码确认后，
`token/userid` 自动写到 `Kugou.json` 的 `authFile` 路径（之后热重载，不用重启）。

也可以手动导入：

```bat
python pluginService\plugins\music\tools\KugouLogin.py --cookie "token=...; userid=..."
```

## 给欣爱的工具

| 工具 | 用途 |
|---|---|
| `kugou_search` | 搜歌（歌名/歌手/hash） |
| `kugou_fetch` | 下载单曲并返回供终端播放的文件 |
| `kugou_playlists` | 查看登录账号的歌单 |
| `kugou_playlist_tracks` | 查看歌单里有哪些歌 |
| `kugou_play_playlist` | 播放整个歌单（逐首取地址、自动连播） |
| `kugou_control` | play / pause / next / prev / stop |
| `kugou_status` | 服务、登录、当前曲目 |
| `kugou_login` | 生成登录二维码 |

## 反风控（参考 N.E.K.O）

- 请求串行 + 最小间隔 1 秒；
- 搜索结果缓存 60 秒、播放地址缓存 10 分钟；
- 失败进入 30 分钟冷却，避免反复打接口；
- `dfid`（设备指纹）持久化；遇到"本次请求需要验证"自动刷新并重试一次；
- 去重（同歌名+歌手只留一条）；
- 登录凭据按文件 mtime 热重载；
- **cookie 必须原样拼进 URL（不能 URL 编码）**：服务端按 `;` 切分，编码后会报"本次请求需要验证"；
- **取地址默认 `quality=flac`（无损）**；`album_audio_id` 必须传 `0` 才会返回真 flac，
  传搜索里的 Audioid 会被降级成 mp3（实测）；
- flac 不可用时自动降级 `320 → 128`，回复里会标注实际格式（无损 / mp3）。

## 说明

- 歌单播放是**逐首**请求 `/song/url`（每首间隔 ≥1 秒、按页补充），不会批量请求；
- 上游 API 是**元数据/播放地址**服务，不能命令酷狗桌面客户端播放指定歌曲；
  所以"点歌"用 API 取地址 + 本地播放器播放（ffplay），"切歌/暂停"由欣爱管理队列。
- 酷狗客户端里正在播放时，也可以用媒体键技能做传输控制（`windows-media-key-playback-control`）。
- 已移除 GUI 截图点击路线，避免路由冲突。
