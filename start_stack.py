"""功能：装配微信 Harness 配置并启动 Core 与配套服务。

实现：从部署配置生成 Harness 设置；托管 Gemma 经 Models 服务加载，不在启动器操作权重或显存。
注册参数：--core-only 仅启动 Core；--ensure-services 仅补启动可选服务。
- 模型定义与 provider 凭据来自 Models 的本机启动接口，通道字段由 Channels 装配。
- 密钥写入 Harness 托管凭据文件 $DSH_HOME/.credentials.yaml（refs 段），**不再依赖环境变量**：
  harness 的解析优先级是「进程环境变量 > 托管凭据文件」，所以只要进程环境里没有同名变量，
  就以本文件为准；每次启动会检测并提示会被环境变量遮蔽的项。
- baseURL 等非机密项仍注入环境变量，便于 patch 里的 !!js 表达式读取。
- 同时把 provider 列表与默认模型写入 $DSH_HOME/settings.yaml（写入前备份），保证生效层与 JSON 一致。
微信连接是一次性操作：token 持久化在本地账号文件中，仅在断连需要重新扫码时才运行登录入口。
"""

from __future__ import annotations
from channels.ChannelBootstrap import ChannelBootstrap

import json
import os
import shutil
import socket
import sys
import time
from pathlib import Path

import yaml
from kernel.registry.ServiceCatalog import ServiceCatalog
from services.StartupState import StartupState
from services.StartupServices import StartupServices
from services.ModelHubGateway import ModelHubGateway
from kernel.process.ProcessLaunch import console_python, creation_flags, run_hidden, spawn_hidden
from facts.FactsClient import FactsClient
from kernel.transport.HttpJson import JsonHttpClient
from kernel.transport.HttpJson import split_url
from coreService.HarnessRuntime import HarnessRuntime


PROJECT_ROOT = Path(__file__).resolve().parent
HARNESS_ROOT = PROJECT_ROOT / "backend"
DSH_HOME = Path(os.environ.get("DSH_HOME") or (PROJECT_ROOT / "runtime" / "dsh"))
os.environ.setdefault("DSH_HOME", str(DSH_HOME))
SETTINGS_FILE = DSH_HOME / "settings.yaml"
CREDENTIALS_FILE = DSH_HOME / ".credentials.yaml"
# 运行期由 webhook 写下的"微信 token 失效"标记（ret=-2 时触发）。
TOKEN_INVALID_FLAG = DSH_HOME / "weixin-token-invalid.flag"
# 协议/推理调节：wireZh=中文短协议；reasoningOff=关闭思考链（更快、更省）。
TUNING_FILE = PROJECT_ROOT / "config" / "harnessTuning.json"


def service_catalog():
    """无参数；读取启动器所属项目根的服务目录。"""
    return ServiceCatalog(root=PROJECT_ROOT)


def load_tuning() -> dict:
    """读协议/推理调节开关，文件缺失时返回空 dict（= 不改默认行为）。"""
    try:
        return json.loads(TUNING_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
# 外部可执行文件一律"环境变量优先 → PATH 查找"，不再写死本机绝对路径（便于拷贝到别的机器）。
def _resolve_bin(env_name: str, *candidates: str, default: str) -> Path:
    configured = os.environ.get(env_name)
    if configured and Path(configured).exists():
        return Path(configured)
    for name in candidates:
        found = shutil.which(name)
        if found:
            return Path(found)
    return Path(default)


def resolve_opencode_cli() -> Path:
    """无参数；复用终端软件定位，优先与桌面相同的CLI，找不到保留旧入口诊断。"""
    configured = os.environ.get("OPENCODE_BIN")
    if configured and Path(configured).is_file():
        return Path(configured)
    try:
        from maintenance.SoftwareCommandResolver import SoftwareCommandResolver
        return Path(SoftwareCommandResolver(PROJECT_ROOT).resolve_command("opencode"))
    except (OSError, ValueError, RuntimeError, ImportError):
        return _resolve_bin("OPENCODE_BIN", "opencode", "opencode.cmd", default="opencode")


def opencode_modern() -> bool:
    """无参数；只检测真实EXE版本，不启动GUI，不将无法探测的候选视为2.x。"""
    if OPENCODE_BIN.suffix.lower() != ".exe" or not OPENCODE_BIN.is_file():
        return False
    result = run_hidden([str(OPENCODE_BIN), "--version"], capture_output=True, timeout=10)
    return result.returncode == 0 and result.stdout.decode("utf-8", "replace").strip().removeprefix("opencode v").startswith("2.")


OPENCODE_BIN = resolve_opencode_cli()
OPENCODE_SERVER_PORT = int(os.environ.get("OPENCODE_SERVER_PORT") or "4096")
OPENCODE_SERVER_URL = os.environ.get("OPENCODE_SERVER_URL") or ("http://127.0.0.1:%d" % OPENCODE_SERVER_PORT)
def load_model_config() -> dict:
    """无参数；从 Models 获取模型配置，由 Channels 补齐通道启动字段。"""
    hub = service_catalog().get_service("modelhub")
    if not hub.get("baseURL"):
        raise RuntimeError("ModelHub 地址未登记")
    config = ModelHubGateway(hub).harness_bootstrap()
    if not isinstance(config.get("providers"), dict) or not config.get("defaultModel"):
        raise ValueError("Models 返回的 Harness 启动配置无效")
    return ChannelBootstrap(PROJECT_ROOT).merge(config)


def collect_secrets(config: dict) -> dict[str, str]:
    """从 JSON 汇总「凭据名 -> 明文值」：各 provider 的 apiKey、微信 token、TTS 凭据。"""
    secrets: dict[str, str] = {}
    for provider in config.get("providers", {}).values():
        if provider.get("apiKeyEnv") and provider.get("apiKey"):
            secrets[provider["apiKeyEnv"]] = str(provider["apiKey"])
    weixin = config.get("weixin", {})
    if weixin.get("tokenEnv") and weixin.get("token"):
        secrets[weixin["tokenEnv"]] = str(weixin["token"])
    tts = config.get("tts", {})
    for env_key, field in (("httpApiKeyEnv", "httpApiKey"), ("appIdEnv", "appId"), ("accessTokenEnv", "accessToken")):
        if tts.get(env_key) and tts.get(field):
            secrets[tts[env_key]] = str(tts[field])
    return secrets


def sync_credentials(config: dict) -> tuple[int, list[str]]:
    """把 JSON 里的密钥写进 Harness 托管凭据文件 $DSH_HOME/.credentials.yaml 的 refs 段。

    只增改自己管理的 ref，保留文件里其它内容（records、别人的 ref）；
    写入前备份，临时文件 + 替换保证原子性。返回 (写入条数, 被环境变量遮蔽的 ref 列表)。
    """
    secrets = collect_secrets(config)
    document: dict = {}
    if CREDENTIALS_FILE.is_file():
        loaded = yaml.safe_load(CREDENTIALS_FILE.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            document = loaded
        shutil.copyfile(CREDENTIALS_FILE,
                        CREDENTIALS_FILE.with_name(CREDENTIALS_FILE.name + ".bak-" + time.strftime("%Y%m%d-%H%M%S")))
    refs = document.get("refs")
    if not isinstance(refs, dict):
        refs = {}
    document.setdefault("version", 1)
    document["refs"] = refs
    for ref, value in secrets.items():
        refs[ref] = value
    CREDENTIALS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = CREDENTIALS_FILE.with_name(CREDENTIALS_FILE.name + ".tmp")
    temporary.write_text(yaml.safe_dump(document, allow_unicode=True, sort_keys=False), encoding="utf-8")
    temporary.replace(CREDENTIALS_FILE)
    # 环境变量优先级更高：进程环境里若已存在同名变量，会遮蔽刚写入的值，必须提示。
    shadowed = sorted(ref for ref in secrets if os.environ.get(ref))
    return len(secrets), shadowed


def remember_python_for_console() -> None:
    """把自己的解释器路径记进 config/console.env（仅在缺失时写）。

    控制台要用 Python 重启链路，但它没法可靠猜到哪一个是能跑通本项目的解释器
    （本机 `python` 指向的那份未必装了 PyYAML）。这里让**能跑通的这个**自报家门，
    控制台直接复用，既准确又可移植。
    """
    path = PROJECT_ROOT / "config" / "console.env"
    try:
        existing = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        prefix = "" if existing.endswith("\n") or existing == "" else "\n"
        additions: list[str] = []
        if "PYTHON=" not in existing:
            additions.append("# 由 start_stack.py 记录：能跑通本项目的解释器\nPYTHON=%s" % sys.executable)
        if "CONSOLE_NODE=" not in existing:
            # 控制台独立 HTTP 服务需要真 Node；把路径交给统一服务启动器。
            # 名字带 CONSOLE_ 前缀，免得和 Node 自己的环境变量（NODE_OPTIONS 等）混在一起。
            node = shutil.which("node")
            if node:
                additions.append("# 由 start_stack.py 记录：真 Node（控制台的本地服务需要它）\nCONSOLE_NODE=%s" % node)
        if additions:
            with path.open("a", encoding="utf-8") as handle:
                handle.write("%s\n%s\n" % (prefix, "\n".join(additions)))
    except OSError:
        pass


def load_console_env(env: dict[str, str]) -> list[str]:
    """读取控制台（console/server.mjs）写入的开关覆盖。

    控制台把"需要重启才生效"的功能开关写进 config/console.env（KEY=VALUE），
    这里读出来注入环境。**已存在的环境变量优先**，避免覆盖外部显式设置。
    """
    path = PROJECT_ROOT / "config" / "console.env"
    if not path.is_file():
        return []
    applied: list[str] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if key and not env.get(key):
            env[key] = value
            applied.append(key)
    return applied


def apply_environment(config: dict, env: dict[str, str]) -> None:
    """把 JSON 中的**地址**注入子进程环境；密钥走托管凭据文件，不再进环境变量。"""
    registry = service_catalog()
    registry.apply_model_config(config)
    registry.apply_environment(env)
    for provider in config.get("providers", {}).values():
        base_env = provider.get("baseURLEnv")
        if base_env and provider.get("baseURL") and not env.get(base_env):
            env[base_env] = provider["baseURL"]
    weixin = config.get("weixin", {})
    # 微信 token 既写凭据文件，也注入环境变量：webhook 的 profile patch 用 !!js process.env 读取。
    for env_name, field in (("baseURLEnv", "baseURL"), ("cdnBaseURLEnv", "cdnBaseURL"), ("tokenEnv", "token")):
        name = weixin.get(env_name)
        if name and weixin.get(field) and not env.get(name):
            env[name] = weixin[field]
    default = config.get("defaultModel", {})
    env["DSH_DEFAULT_PROVIDER"] = default.get("provider", "")
    env["DSH_DEFAULT_MODEL"] = default.get("model", "")
    env["DSH_STACK_ROOT"] = str(PROJECT_ROOT)
    # QQ 官方机器人通道（可选）：有凭据才注入，profile patch 里那行按 QQ_BOT_APP_ID 决定是否挂载。
    qq = config.get("qq") or {}
    if qq.get("appId") and qq.get("clientSecret"):
        env["QQ_BOT_APP_ID"] = str(qq["appId"])
        env["QQ_BOT_CLIENT_SECRET"] = str(qq["clientSecret"])
    # 共享会话（用户要求"微信和 QQ 单聊聊同一段"）：两边都读 $DSH_HOME/shared-session.txt，
    # 微信侧负责在"清空上下文"后改写它（带代次后缀），QQ 每次读文件跟随。
    # 不想要共享时把这里删掉或设 DSH_SESSION_SHARED=0 即可回到各自独立会话。
    if os.environ.get("DSH_SESSION_SHARED", "1").strip() not in {"0", "off", "false"}:
        shared_file = DSH_HOME / "shared-session.txt"
        try:
            DSH_HOME.mkdir(parents=True, exist_ok=True)
            if not shared_file.exists() or shared_file.read_text(encoding="utf-8-sig").strip() == "":
                shared_file.write_text("main\n", encoding="utf-8")
            env["DSH_SESSION_SHARED"] = "1"
        except OSError as error:
            print("shared_session_setup_failed=" + str(error))
    # 权限全自动：沙箱 danger-full-access + 审批 never，微信链路无需人工批准。
    env.setdefault("DSH_PERMISSION_MODE", "danger-full-access")
    # 中文短协议按 config/harnessTuning.json 开关（A/B 实测：输入 -61%）。
    tuning = load_tuning()
    env["DSH_WIRE_ZH"] = "1" if tuning.get("wireZh") else "0"
    print("wire_zh=" + env["DSH_WIRE_ZH"] + " reasoning_off=" + ("1" if tuning.get("reasoningOff") else "0"))
    # 诊断探针：把模型请求摘要与原始流事件写成 JSONL，排查"模型到底回了什么"。
    # 设 DSH_LLM_PROBE_LOG=0 可关闭；默认写到 runtime/llm-probe.log。
    probe_env = os.environ.get("DSH_LLM_PROBE_LOG")
    if probe_env is None:
        env["DSH_LLM_PROBE_LOG"] = str(PROJECT_ROOT / "runtime" / "llm-probe.log")
    elif probe_env.strip() in {"0", "off", "false"}:
        env.pop("DSH_LLM_PROBE_LOG", None)
    else:
        env["DSH_LLM_PROBE_LOG"] = probe_env.strip()
    # 代理：opencode/Codex 这些 Node 工具**不会**自动使用 Windows 系统代理（Clash 的"系统代理"），
    # 必须显式给 HTTP(S)_PROXY，否则访问境外 API 会 ProviderHeaderTimeoutError / Cannot connect。
    # 这里自动探测常见 Clash 端口并注入；已显式设置过则尊重原值；DSH_STACK_PROXY=0 可关闭。
    #
    # 但微信/QQ 的平台接口是境内直连：走代理只会被代理隧道拖死（2026-11-02 实测：Clash 的 1080
    # 还在监听但隧道已断，直连 0.17s 拿到响应，走代理 12s 超时），表现为
    # "gateway 连接失败：TimeoutError / 连接器启动失败：AbortError"，两条通道全哑。
    # 所以平台域名一律加进 NO_PROXY（与已有值合并，不覆盖用户显式设置）。
    if os.environ.get("DSH_STACK_PROXY", "").strip() != "0":
        if not env.get("HTTPS_PROXY") and not env.get("https_proxy"):
            proxy = detect_local_proxy()
            if proxy:
                env["HTTPS_PROXY"] = proxy
                env["HTTP_PROXY"] = proxy
                bypass = [item.strip() for item in
                          (env.get("NO_PROXY") or env.get("no_proxy") or "127.0.0.1,localhost,::1").split(",")
                          if item.strip()]
                for host in ("qq.com", "weixin.qq.com", "api.sgroup.qq.com",
                             "ilinkai.weixin.qq.com", "novac2c.cdn.weixin.qq.com"):
                    if host not in bypass:
                        bypass.append(host)
                env["NO_PROXY"] = ",".join(bypass)
                env["no_proxy"] = env["NO_PROXY"]
                print("proxy_detected=" + proxy)
    # 微信链路诊断日志（compose/agent 轨迹），默认开启便于排查。
    env.setdefault("DSH_WEIXIN_DEBUG_LOG", str(PROJECT_ROOT / "runtime" / "weixin-debug.log"))
    # 微信链路结构化探针（ingress/state/inbound/outbound/lifecycle/turn-context）。
    # 设 DSH_WEIXIN_PROBE_LOG=0 可关闭；默认写到 runtime/weixin-probe.log。
    probe_backend = os.environ.get("DSH_WEIXIN_PROBE_LOG")
    if probe_backend is None:
        env["DSH_WEIXIN_PROBE_LOG"] = str(PROJECT_ROOT / "runtime" / "weixin-probe.log")
    elif probe_backend.strip() in {"0", "off", "false"}:
        env.pop("DSH_WEIXIN_PROBE_LOG", None)
    else:
        env["DSH_WEIXIN_PROBE_LOG"] = probe_backend.strip()
    # SQLite 状态库（delivery/outbox/route/cursor/turn_context/lease 的唯一来源）。
    env.setdefault("DSH_WEIXIN_STATE_DB", str(DSH_HOME / "weixin-state.db"))


def yaml_string(value: str) -> str:
    """把字符串安全地写成 YAML 双引号标量。"""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def proxy_port_works(port: int) -> bool:
    """参数 port：本机端口；用一次真实 CONNECT 判断它是不是可用的 HTTP 代理。

    只测"端口能连上"是不够的：本机 1080 曾由系统服务占用（不是代理），
    启动器误当成 Clash，结果微信 iLink / QQ 网关的所有出站请求都走死代理、
    表现为"消息发不出去、连接一直超时"。
    """
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0) as probe:
            probe.settimeout(2.0)
            probe.sendall(b"CONNECT ilinkai.weixin.qq.com:443 HTTP/1.1\r\n"
                          b"Host: ilinkai.weixin.qq.com:443\r\n\r\n")
            head = probe.recv(64)
            first_line = head.split(b"\r\n", 1)[0]
            return first_line.startswith(b"HTTP/1.") and b" 200" in first_line
    except OSError:
        return False


def detect_local_proxy() -> str | None:
    """探测本机代理端口（Clash 常见 7897/7890，其次 10809/1080）。

    Node 系工具（opencode / codex）不读 Windows 系统代理，只认 HTTP(S)_PROXY；
    漏配的典型症状就是"浏览器能上、脚本连不上"。
    """
    for port in (7897, 7890, 10809, 1080):
        # 必须验证"确实是能用的 HTTP 代理"，不能只看端口有没有人监听。
        if proxy_port_works(port):
            return "http://127.0.0.1:%d" % port
    return None


def render_settings(config: dict) -> str:
    """渲染 JSON 到 settings.yaml 的 provider 列表和默认模型。"""
    tuning = load_tuning()
    lines = ["llm-pi-ai:", "  providers:"]
    for name, provider in config.get("providers", {}).items():
        lines.append("    " + name + ":")
        lines.append("      displayName: " + yaml_string(str(provider.get("displayName", name))))
        # 无鉴权的本地模型不声明凭据引用；空字符串会让整个模型适配器注册失败。
        key_ref = str(provider.get("apiKeyEnv") or "").strip()
        if key_ref:
            lines.append("      apiKeyEnv: " + yaml_string(key_ref))
        if provider.get("api"):
            lines.append("      api: " + yaml_string(str(provider["api"])))
        if provider.get("baseURL"):
            lines.append("      baseURL: " + yaml_string(str(provider["baseURL"])))
        # 单次请求与流空闲超时：慢响应不要过早判成故障（毫秒）。
        if provider.get("timeoutMs"):
            lines.append("      timeoutMs: " + str(int(provider["timeoutMs"])))
        if provider.get("streamIdleTimeoutMs"):
            lines.append("      streamIdleTimeoutMs: " + str(int(provider["streamIdleTimeoutMs"])))
        if provider.get("websocketConnectTimeoutMs"):
            lines.append("      websocketConnectTimeoutMs: " + str(int(provider["websocketConnectTimeoutMs"])))
        # 模型容量：GUI 里改的"上下文窗口"落到这里（harness 用它算压缩阈值）
        if provider.get("defaultContextWindow"):
            lines.append("      defaultContextWindow: " + str(int(provider["defaultContextWindow"])))
        # 供应商默认思考档位（off/minimal/low/medium/high…）：不写则由网关自定。
        # 例：qwen 配 "low" 表示默认开低档思考，请求没显式指定 effort 时生效。
        if provider.get("reasoning"):
            lines.append("      reasoning: " + yaml_string(str(provider["reasoning"])))
        # 供应商级 compat 开关（如百炼不支持 developer 角色：supportsDeveloperRole: false）。
        compat = provider.get("compat")
        if isinstance(compat, dict) and compat:
            lines.append("      compat:")
            for key, value in compat.items():
                if isinstance(value, bool):
                    lines.append("        " + str(key) + ": " + ("true" if value else "false"))
                else:
                    lines.append("        " + str(key) + ": " + yaml_string(str(value)))
        models = provider.get("models") or []
        if models:
            lines.append("      models:")
            for model in models:
                lines.append("        - id: " + yaml_string(str(model.get("id", ""))))
                lines.append("          name: " + yaml_string(str(model.get("name", model.get("id", "")))))
                inputs = model.get("input")
                if inputs:
                    lines.append("          input: [" + ", ".join(yaml_string(str(item)) for item in inputs) + "]")
                if model.get("contextWindow"):
                    lines.append("          contextWindow: " + str(int(model["contextWindow"])))
                # 思考档位声明：让 pi-ai 认得 low/medium/high（否则默认档位会被当成不支持）。
                # off 留空 = 支持、不发参数（交给网关默认）；其余必须给线上值。
                efforts = model.get("reasoningEfforts")
                if isinstance(efforts, dict) and efforts:
                    lines.append("          reasoningEfforts:")
                    for level in ("off", "minimal", "low", "medium", "high", "xhigh", "max"):
                        if level in efforts:
                            wire = efforts[level]
                            lines.append("            " + level + ": " + (yaml_string(str(wire)) if wire else ""))
                # 关思考链：小模型在"聊天/干活"场景里思考经常是空转，关掉后首字更快、输出更少
                if tuning.get("reasoningOff"):
                    lines.append("          reasoning: " + yaml_string("off"))
    default = config.get("defaultModel", {})
    lines.append("agent-default-model:")
    lines.append("  provider: " + yaml_string(str(default.get("provider", ""))))
    lines.append("  model: " + yaml_string(str(default.get("model", ""))))
    if default.get("reasoningEffort"):
        lines.append("  reasoningEffort: " + yaml_string(str(default["reasoningEffort"])))
    return "\n".join(lines) + "\n"


def sync_settings(config: dict) -> None:
    """把 JSON 的 provider/默认模型同步进 settings.yaml，保留其它顶层配置，写入前备份。"""
    existing = ""
    if SETTINGS_FILE.is_file():
        existing = SETTINGS_FILE.read_text(encoding="utf-8")
        backup = SETTINGS_FILE.with_name("settings.yaml.bak-" + time.strftime("%Y%m%d-%H%M%S"))
        shutil.copyfile(SETTINGS_FILE, backup)
    kept: list[str] = []
    skip = False
    for line in existing.splitlines():
        if line and not line[0].isspace() and line.rstrip().endswith(":"):
            skip = line.split(":", 1)[0] in {"llm-pi-ai", "agent-default-model"}
        if not skip:
            kept.append(line)
    head = "\n".join(kept).strip()
    content = (head + "\n" if head else "") + render_settings(config)
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(content, encoding="utf-8")


def opencode_server_reachable() -> bool:
    """探测 opencode server 端口是否已就绪。"""
    with socket.socket() as probe:
        probe.settimeout(1.5)
        return probe.connect_ex(("127.0.0.1", OPENCODE_SERVER_PORT)) == 0


def ensure_opencode_server(env: dict[str, str]) -> str:
    """确保常驻 opencode server 在跑。

    脱离 server 时 `opencode run -s <会话>`（含 --fork）会无限阻塞、不返回；
    经 server（--attach）后同样的续会话调用约 15 秒返回。这里开机即拉起，避免模型踩坑。
    """
    cfg = service_catalog().get_service("opencode")
    if cfg["management"] != "managed":
        return cfg["management"]
    if opencode_modern():
        result = run_hidden([str(OPENCODE_BIN), "service", "start"], capture_output=True, timeout=30, env=env)
        return "shared_service_ready" if result.returncode == 0 else "shared_service_failed"
    global OPENCODE_SERVER_PORT
    OPENCODE_SERVER_PORT = cfg["port"]
    if opencode_server_reachable():
        return "already_running"
    if not OPENCODE_BIN.is_file():
        return "skipped_bin_missing"
    spawn_silent([str(OPENCODE_BIN), "serve", "--port", str(OPENCODE_SERVER_PORT)],
                 PROJECT_ROOT, env, "opencode-server.log")
    for _ in range(30):
        if opencode_server_reachable():
            return "started"
        time.sleep(1)
    return "started_unverified"


def ensure_gemma_server(env: dict[str, str]) -> str:
    """env 为子进程环境；本地默认模型只通过 Models 服务请求加载。"""
    registry = service_catalog()
    cfg = registry.get_service("llm")
    registry.apply_environment(env)
    if cfg["management"] != "managed":
        return cfg["management"]
    hub = registry.get_service("modelhub")
    if not hub.get("baseURL"):
        raise RuntimeError("ModelHub 地址未登记")
    result = ModelHubGateway(hub).load("llm-gemma")
    if result.get("ok") is not True or result.get("model") != "llm-gemma":
        raise RuntimeError("ModelHub 加载 llm-gemma 失败：" + str(result.get("error") or result))
    return "modelhub_ready"


def check_weixin_token(config: dict) -> tuple[str, str]:
    """用一次轻量请求探活微信 iLink token。

    只调 notifystart（不发送消息、不影响会话），判断凭据是否还能用。
    注意：notifystart 能过**不代表**发送能过（实测 token 失效时它仍返回 ret:0），
    所以这里只把明确的鉴权失败当作"失效"，真正的失效检测放在运行期的 ret=-2 上报。

    @returns (状态, 说明)；状态取值：ok / invalid / unreachable / skipped
    """
    weixin = config.get("weixin", {})
    token = weixin.get("token")
    if not token:
        return "skipped", "配置里没有 weixin.token"
    base = str(weixin.get("baseURL") or "https://ilinkai.weixin.qq.com").rstrip("/")
    payload = json.dumps({"base_info": {"channel_version": "dsh-stack-check", "bot_agent": "DeepSeekHarness"}}).encode("utf-8")
    try:
        client = JsonHttpClient(base, token=None, timeout=10, limit=2 * 1024 * 1024,
                                proxy=True, redirect=False,
                                headers={"Content-Type": "application/json",
                                         "Authorization": "Bearer " + str(token),
                                         "AuthorizationType": "ilink_bot_token",
                                         "X-WECHAT-UIN": "c3RhY2s="})
        body = client.request_json("POST", "/ilink/bot/msg/notifystart", {
            "base_info": {"channel_version": "dsh-stack-check", "bot_agent": "DeepSeekHarness"}})
    except Exception as error:  # noqa: BLE001
        return "unreachable", str(error)
    ret = body.get("ret")
    if ret in (0, None):
        # 服务端 on 线不代表发送可用：运行期若记过 ret=-2，以那个更可靠的信号为准。
        marker = TOKEN_INVALID_FLAG
        if marker.is_file():
            detail = marker.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[-1:]
            return "invalid", "运行期记录到发送被拒（%s）" % (detail[0] if detail else "ret=-2")
        return "ok", "notifystart ret=0"
    return "invalid", "notifystart 返回 %s：%s" % (ret, body.get("errmsg"))


def spawn_silent(command: list[str], cwd: Path, env: dict[str, str], log_name: str):
    """静默启动一个后台进程：不弹任何窗口，输出重定向到 runtime/<log_name>。

    窗口版启动容易被误关（一关就整个服务没了），所以统一走隐藏窗口 + 日志落盘。
    日志可用于排查；窗口只在"需要人工操作"时保留（例如微信扫码登录）。

    参数：
        command：命令列表，首项为可执行文件（pythonw 会被换成 python，见下方说明）。
        cwd：子进程工作目录；env：完整环境变量；log_name：runtime 下的日志文件名。
    """
    log_path = PROJECT_ROOT / "runtime" / log_name
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(log_path, "a", encoding="utf-8", errors="replace")
    handle.write("\n===== %s 启动 =====\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
    handle.flush()
    # 关键：这里只能用 CREATE_NO_WINDOW，**不能用 DETACHED_PROCESS**。
    # DETACHED 会让本进程没有控制台，之后它拉起的 tasklist / git / powershell /
    # MCP 的 python 等控制台子进程都会各自新建一个可见黑窗（实测复现）。
    # CREATE_NO_WINDOW 给它一个"存在但不可见"的控制台，子孙进程继承它，全程无窗口。
    argv = list(command)
    argv[0] = console_python(argv[0])
    return spawn_hidden(argv, cwd=str(cwd), env=env,
                        stdout=handle, stderr=handle)


# 活跃源码里必须存在的"新架构"目录。历史上有过两份极易混淆的 harness 副本
# （微信Harness链路\deepseek-harness、微信Harness链路\connector），改错副本会
# "看着改好了但不生效"。这里用新架构目录做指纹：指向旧副本时直接拒绝启动。
REQUIRED_SOURCE_MARKERS = (
    Path("packages") / "webhook" / "webhook-weixin" / "src" / "coordination",
    Path("packages") / "webhook" / "webhook-weixin" / "src" / "state",
    Path("packages") / "webhook" / "webhook-weixin" / "src" / "transport",
)


def verify_harness_source() -> None:
    """启动前钉死"真实执行路径"，fail-closed：指向旧副本/残缺源码就拒绝启动。"""
    if not HARNESS_ROOT.is_dir():
        raise FileNotFoundError("harness 源码目录不存在: " + str(HARNESS_ROOT))
    missing = [str(m) for m in REQUIRED_SOURCE_MARKERS if not (HARNESS_ROOT / m).is_dir()]
    if missing:
        raise RuntimeError(
            "harness 源码疑似旧副本/残缺（缺少新架构目录: " + ", ".join(missing) + "）\n"
            + "  实际路径: " + str(HARNESS_ROOT) + "\n"
            + "  唯一可用源码应为当前安装目录的 backend，请勿指向备份或 *removed* 目录。"
        )
    # 游离副本告警：只提示，不阻断（它们不参与运行）。
    stray = [p.name for p in PROJECT_ROOT.glob("deepseek-harness*")
             if p.is_dir() and p.resolve() != HARNESS_ROOT.resolve()]
    stray += [p.name for p in PROJECT_ROOT.glob("connector*") if p.is_dir()]
    if stray:
        print("WARNING: 项目内存在未使用的 harness 副本（勿修改，实际运行的是 "
              + str(HARNESS_ROOT) + "）: " + ", ".join(sorted(stray)))


# ── 单实例 / 自愈 ─────────────────────────────────────────────────────────────
# 自启动最容易踩的两个坑，全在这里兜住：
#   1. 上一次进程被强杀后 consumer_lease 还留着它的 pid → 新实例被"已有消费者"挡回；
#   2. 守护/手动/自启动同时拉起 → 两个实例互抢 lease 与端口，谁都起不来。
LOCK_FILE = Path(os.environ.get("DSH_STACK_LOCK") or (PROJECT_ROOT / "runtime" / "stack.lock.v3"))
def catalog_port(service: str, field: str) -> int:
    """service/field 为服务目录字段；目录缺失端口时显式失败。"""
    value = service_catalog().get_service(service).get(field)
    parsed = split_url(str(value or ""))
    if parsed.port is None:
        raise RuntimeError("ServiceCatalog 未提供 %s.%s 端口" % (service, field))
    return int(parsed.port)


HARNESS_PORT = int(os.environ["DSH_HARNESS_PORT"]) if os.environ.get("DSH_HARNESS_PORT") else None
HARNESS_INJECT_PORT = int(os.environ["DSH_WEIXIN_INJECT_PORT"]) if os.environ.get("DSH_WEIXIN_INJECT_PORT") else None


def resolve_runtime_ports() -> tuple[int, int]:
    """无参数；启动前从 ServiceCatalog 解析 Core 与微信注入口端口。"""
    web = HARNESS_PORT if HARNESS_PORT is not None else catalog_port("core", "webURL")
    inject = HARNESS_INJECT_PORT if HARNESS_INJECT_PORT is not None else catalog_port("channels", "weixinAdminURL")
    return int(web), int(inject)


def port_open(port: int, host: str = "127.0.0.1", timeout: float = 1.2) -> bool:
    """探测本机端口是否有进程在监听（只看"能不能连上"，不发任何业务请求）。"""
    with socket.socket() as probe:
        probe.settimeout(timeout)
        return probe.connect_ex((host, port)) == 0


def process_alive(pid: int) -> bool:
    """判断 pid 是否还活着（用 tasklist，避免 psutil 依赖）。"""
    if pid <= 0:
        return False
    try:
        result = run_hidden(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        return str(pid) in (result.stdout or "")
    except OSError:
        return False


_STACK_HANDLE = None


def acquire_lock() -> bool:
    """无参数；持有操作系统文件锁至启动结束，关闭“先读 PID 再写入”的并发窗口。"""
    global _STACK_HANDLE
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    handle = LOCK_FILE.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            if os.fstat(handle.fileno()).st_size == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()).encode("ascii"))
        handle.flush()
    except OSError:
        handle.close()
        print("stack_lock=held，本次不重复启动")
        return False
    _STACK_HANDLE = handle
    return True


def release_lock() -> None:
    """无参数；关闭持锁句柄；保留锁文件，避免另一个进程等待期间锁路径被替换。"""
    global _STACK_HANDLE
    if _STACK_HANDLE is not None:
        _STACK_HANDLE.close()
        _STACK_HANDLE = None


def kill_orphan_harness() -> None:
    """无参数；复用严格进程识别清理孤儿，不按任意命令文本匹配维护工具。"""
    try:
        from tools.stop_stack import kill_harness
        if kill_harness():
            time.sleep(2)
    except OSError:
        pass


def recover_weixin_startup() -> None:
    """通过 Facts 恢复启动前遗留的微信投递和租约。"""
    try:
        result = FactsClient(root=PROJECT_ROOT).maintain_weixin("startup")
        if result.get("deadPid") is not None:
            print(f"lease_cleared=pid:{result['deadPid']}")
        if result.get("released"):
            print(f"deliveries_released={result['released']}")
    except (OSError, ValueError, RuntimeError) as error:
        print(f"weixin_startup_recovery_unavailable={type(error).__name__}")


def ensure_guard_service(env: dict[str, str]) -> str:
    """确保链路兜底巡检常驻（每 60 秒：释放卡住投递、清死租约、检查 QQ 网关、补跑技能复盘）。

    注意日志分两个文件：
    - 巡检**自己写的**结论 → runtime/guard-service.log（带时间戳、可 grep）；
    - 进程的 stdout/stderr → runtime/guard-service.console.log。
    两者绝不能是同一个文件：两个句柄写同一份文件，轻则每行重复两遍，
    重则像 2026-10-29 03:00 那次一样直接 PermissionError 把进程带崩。
    """
    pid_file = PROJECT_ROOT / "runtime" / "guard.pid"
    if pid_file.is_file():
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            if process_alive(pid):
                return "already_running"
        except (OSError, ValueError):
            pass
    process = spawn_silent(
        [sys.executable, str(PROJECT_ROOT / "tools" / "guardService.py"), "--loop"],
        PROJECT_ROOT, env, "guard-service.console.log",
    )
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(process.pid), encoding="utf-8")
    return "started"


def ensure_task_report(env: dict[str, str]) -> str:
    """env为已同步环境；完成观测归独立终端客户端，主程序不再拉起旧通知观察者。"""
    if (PROJECT_ROOT / "config" / "terminalConnection.json").is_file():
        # 完成观测已交给独立终端客户端，主进程不再创建第二个通知观察者。
        return "terminal_connection_managed"
    return "terminal_connection_not_configured"


def ensure_voice_gateway(env: dict[str, str]) -> str:
    """env 为启动环境；从通道服务目录确定语音端口并拉起统一消息网关。"""
    voice = service_catalog().get_service("channels")["voiceBaseURL"]
    port = int(env.get("SYNLOVE_VOICE_GATEWAY_PORT") or split_url(voice).port or 0)
    if not 1 <= port <= 65535:
        raise ValueError("Channels 语音监听端口未登记")
    if port_open(port):
        return "already_running"
    done = run_hidden(["schtasks", "/run", "/tn", "SynLove-MessageGateway"],
                      capture_output=True, timeout=30)
    if done.returncode != 0:
        return "message_gateway_start_failed"
    for _ in range(60):
        time.sleep(0.5)
        if port_open(port):
            return "started_message_gateway"
    return "start_unverified"


def wait_harness_ready(process, seconds: int = 120, startup=None) -> bool:
    """检查 process 和双端口，startup 提供取消状态，seconds 为最长等待时间。"""
    global HARNESS_PORT, HARNESS_INJECT_PORT
    HARNESS_PORT, HARNESS_INJECT_PORT = resolve_runtime_ports()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        if startup is not None and startup.was_stopped():
            return False
        if port_open(HARNESS_PORT) and port_open(HARNESS_INJECT_PORT):
            return True
        time.sleep(2)
    return False



def main() -> int:
    """从 JSON 加载配置、注入环境并同步 settings，然后启动后台服务。"""
    core = service_catalog().get_service("core")
    if core["management"] == "external":
        from microServices.ServiceManager import ServiceManager
        ServiceManager(PROJECT_ROOT).ensure_service("core")
        print("core=external；仅使用远程核心，未启动本机消费者或守护")
        return 0
    if core["management"] == "disabled":
        print("core=disabled")
        return 0
    global HARNESS_PORT, HARNESS_INJECT_PORT
    HARNESS_PORT, HARNESS_INJECT_PORT = resolve_runtime_ports()
    core_only = "--core-only" in sys.argv
    startup = StartupState(PROJECT_ROOT)
    startup.record_stage("requested")
    from microServices.ServiceManager import ServiceManager
    ServiceManager(PROJECT_ROOT, service_catalog()).ensure_service("modelhub")
    # 开机延时任务入口：只补拉起可选服务（微服务、语音网关、守护等），不重复启动 harness。
    if "--ensure-services" in sys.argv:
        config = load_model_config()
        env = os.environ.copy()
        apply_environment(config, env)
        load_console_env(env)
        service_catalog().apply_environment(env)
        service_catalog().apply_model_config(config, env)
        startup.record_stage("ensure_services")
        pid = StartupServices(PROJECT_ROOT).detach_start(env)
        print("optional_services_pid=" + str(pid))
        return 0
    # 幂等：已经在跑就直接返回，避免守护/自启动/手动同时拉起造成多实例互抢
    if port_open(HARNESS_PORT) and port_open(HARNESS_INJECT_PORT):
        startup.complete_start()
        startup.record_stage("already_ready")
        print(f"already_running ports={HARNESS_PORT},{HARNESS_INJECT_PORT}，跳过启动")
        return 0
    # 没有健康实例时才清理残留：孤儿进程 + 死进程留下的 lease
    kill_orphan_harness()
    recover_weixin_startup()
    verify_harness_source()
    print("harness_source=" + str(HARNESS_ROOT))
    config = load_model_config()
    env = os.environ.copy()
    apply_environment(config, env)
    remember_python_for_console()
    console_keys = load_console_env(env)
    # 控制台环境只提供密钥等补充项；端点和生命周期仍由注册表统一决定。
    service_catalog().apply_environment(env)
    service_catalog().apply_model_config(config, env)
    if console_keys:
        print("console_env_applied=" + ",".join(console_keys))
    sync_settings(config)
    secret_count, shadowed = sync_credentials(config)
    if shadowed:
        print("WARNING: 以下凭据名已存在于当前环境变量，会遮蔽 JSON 里的值（请清掉环境变量后重启）："
              + ", ".join(shadowed))
    print("credentials_synced=" + str(CREDENTIALS_FILE) + " refs=" + str(secret_count))
    if not opencode_modern():
        env.setdefault("OPENCODE_SERVER_URL", OPENCODE_SERVER_URL)
    env.setdefault("OPENCODE_BIN", str(OPENCODE_BIN))
    startup.record_stage("config_ready")
    # 云端对话不等待本地显存。仅当默认对话确实使用本地模型时同步准备LLM；
    # 记忆维护等低频本地推理由Harness既有按需机制处理。
    llm = service_catalog().get_service("llm")
    if (llm["management"] == "managed" and
            config.get("defaultModel", {}).get("provider") == llm.get("provider", "gemma-local")):
        print("llm=" + ensure_gemma_server(env))
    if startup.was_stopped():
        startup.record_stage("cancelled")
        return 1
    # 不在启动前调用notifystart或消费历史token告警；真实鉴权交给唯一通道消费者。
    runtime = HarnessRuntime(PROJECT_ROOT, HARNESS_INJECT_PORT, web_port=HARNESS_PORT)
    harness = runtime.start(env)
    startup.record_stage("harness_spawned")
    print("model_config_source=ModelHub")
    print("settings_synced=" + str(SETTINGS_FILE))
    print("dsh_harness_pid=" + str(harness.pid))
    print("harness service started (silent, log=runtime/harness-run.log)")
    # 等真正就绪再返回：自启动脚本/守护据此判断成功与否（失败会重试，而不是"看起来启动了"）
    if wait_harness_ready(harness, 480, startup) and not startup.was_stopped():
        startup.complete_start()
        startup.record_stage("core_ready")
        if not core_only:
            print("optional_services_pid=" + str(StartupServices(PROJECT_ROOT).detach_start(env)))
        print("harness_ready=1")
        return 0
    exit_code = harness.poll()
    stage = "core_exited" if exit_code is not None else "core_timeout"
    startup.record_stage("cancelled" if startup.was_stopped() else stage)
    print(f"harness_ready=0 stage={stage} exit={exit_code}，详见 runtime/harness-run.log")
    if not runtime.stop():
        print(f"harness_stop_failed pid={harness.pid}")
    return 1


if __name__ == "__main__":
    if not acquire_lock():
        raise SystemExit(0)
    try:
        raise SystemExit(main())
    finally:
        release_lock()
