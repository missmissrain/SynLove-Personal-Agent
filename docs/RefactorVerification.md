# 重构验证与复跑

以下命令在开发副本或服务器隔离工作区执行。只提交`update-20261130`；不要切换生产main、重置生产数据库或使用真实平台发送作为测试。当前验收摘要见[最终报告](证据/重构最终回归与清单验收20261213.json)。反向横屏物理传感器测试按用户明确要求跳过；两横屏布局检查与此项区分记录。

## 主仓Python和Node

在personal-agent根目录执行，使用本次指定的Python和UTF-8。Node源码用例包含TypeScript参数属性，需启用转换；MCP用例需要显式提供Python。

```powershell
$env:PYTHONUTF8 = '1'
$env:DSH_PYTHON = 'D:/py39/python.exe'
& $env:DSH_PYTHON -X utf8 -m unittest discover -s tests -p '*Tests.py'
& $env:DSH_PYTHON -X utf8 -m unittest discover -s tests -p '*Test.py'
$files = @(rg --files -g '*.test.*' -g '*Tests.cjs' -g '*Test.cjs' -g '*Tests.mjs' -g '*Test.mjs' -g '!runtime/**' -g '!**/node_modules/**' -g '!备份/**' -g '!**/lib/**')
node --experimental-transform-types --test --test-concurrency=1 @files
Push-Location backend
node node_modules/typescript/bin/tsc --noEmit -p tsconfig.json
Pop-Location
& $env:DSH_PYTHON -X utf8 tools/CheckArchitecture.py
```

本轮实际结果：774项（1跳过）+24项、Node 210项、94份自有TS类型覆盖。主仓跳过项是未随独立交付提供的旧外部`SetRelayTimeouts.ps1`配套脚本；现役RelayBusinessTimeoutTests已执行。不能将未提供的旧外部脚本报告为通过。

## Models及PC终端

在backend-service或terminal-pc根目录执行。共享kernel属于主仓，必须提供给当前进程及其测试子进程；只改本轮环境，不改全局Python配置。

```powershell
$env:PYTHONUTF8 = '1'
$shared = (Resolve-Path ../personal-agent).Path
$env:PYTHONPATH = $shared
D:/py39/python.exe -X utf8 -m unittest discover -s tests -p '*Tests.py'
D:/py39/python.exe -X utf8 ../personal-agent/tools/CheckArchitecture.py --root .
```

本轮Models 64项、PC 128项通过。PC默认不连接未显式提供的Hub，因此二进制协议用例默认跳过；本轮另建随机回环Hub实际补跑1项通过，验证原始1MiB字节、签名和双工不互相阻塞，并回收Hub与端口。自行补跑时，`SYNLOVE_TEST_RELAY_URL`必须指向测试Hub完整API根（包含`/v1`），不得填写生产Hub。

## Android

在安卓仓库根执行。现有英文路径缓存用于避免Windows中文Gradle缓存路径下测试worker加载失败；`--rerun-tasks`保证实际执行，而非引用旧报告。

```powershell
./gradlew.bat --gradle-user-home ../../BuildCache/GradleAcceptance :app:testDebugUnitTest :app:testReleaseUnitTest --rerun-tasks --console=plain
npm test
```

本轮Debug/Release各47项、页面17项通过。新增回归验证多次启动同一服务仍向系统确认前台保护，以及用户停用连接后开机不得擅自重启。仅新增测试，不改变68/2.2.30安装包；VPS安装与息屏恢复见[生命周期证据](证据/安卓OTA生命周期修复验收20261213.json)。

## 服务器隔离宿主

`StackHostAcceptance`拒绝生产目录，只接受`refactor-acceptance-*`下的主仓。提前明确共享kernel和隔离依赖，不能把缺依赖的启动失败忽略为通过。

```powershell
$isolated = 'G:/SynLove-houtai/repos/refactor-acceptance-20261213-current'
$env:PYTHONUTF8 = '1'
$env:DSH_PYTHON = 'G:/runtimes/Python312/python.exe'
$env:PYTHONPATH = "$isolated/personal-agent;$isolated/.deps;$isolated/backend-service"
& $env:DSH_PYTHON -X utf8 "$isolated/personal-agent/tools/acceptance/StackHostAcceptance.py" --root "$isolated/personal-agent"
```

本轮四次真实就绪观察、Facts停止后新指令503、旧ID查询恢复、Facts重启后执行及全部进程/端口回收通过。该检查是宿主/依赖验收；完整HTTP/MCP业务、持久化和分域恢复另见[业务矩阵](证据/服务业务与分域恢复统一验收20261213.json)。它们使用真实服务与仓储，计算模型和外部平台使用隔离替身，不等同真实模型质量或生产网络验收。

能力探针的真实CLI筛选、公共HTTP、重定向拒绝和设备副作用边界由CapabilityProbeBoundaryTests等用例覆盖；不要为了让`VerifyCapabilities.py`全绿而对未部署的生产服务或真实设备执行深度探针。
