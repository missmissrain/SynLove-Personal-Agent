"""功能：服务目录的合并视图与受限端点登记——端口、超时、健康地址、守护任务。

实现：直接解析服务配置、环境覆盖与生命周期参数，叠加 config/watchdog.json 的
     健康地址与计划任务名；每次查询解析当前环境覆盖，配置错误直接上报。
注册参数：root 为仓库根；path 可指定配置路径，voice_path 可指定语音路由配置，registry 可注入查询替身。
"""

import json
import os
import re
from kernel.registry.ProjectPaths import model_config
from kernel.security.ServiceCredential import ServiceCredential
from kernel.security.ServiceTls import ServiceTls
from pathlib import Path
from kernel.transport.HttpJson import split_url
from kernel.process.ServiceLease import ServiceLease
from kernel.storage.AtomicJson import AtomicJson


class ServiceCatalog:
    """端口与健康信息的唯一目录入口；受限更新仅供 Core 调用。"""

    DEFAULTS = {
        "core": {"port": 8790, "timeoutSeconds": 240,
                 "webURL": "http://127.0.0.1:3080",
                 "upstreamURL": "http://127.0.0.1:3082"},
        "console": {"port": 3082, "timeoutSeconds": 30,
                     "management": "managed"},
        "session": {"port": 8801, "timeoutSeconds": 120},
        "facts": {"port": 8802, "timeoutSeconds": 3},
        "proactive": {"port": 8820, "timeoutSeconds": 120},
        "terminal": {"port": 17864, "timeoutSeconds": 30},
        "channels": {"port": 8805, "timeoutSeconds": 30,
                      "voiceBaseURL": "http://127.0.0.1:8812",
                      "weixinAdminURL": "http://127.0.0.1:3081",
                      "qqAdminURL": "http://127.0.0.1:3083",
                      "terminalAdminURL": "http://127.0.0.1:17864"},
        "plugins": {"port": 8830, "timeoutSeconds": 120, "management": "external"},
        "windows": {"port": 17865, "timeoutSeconds": 120, "management": "external"},
        "modelhub": {"port": 8810, "timeoutSeconds": 30, "management": "external"},
        "primaryAgent": {"port": 8813, "timeoutSeconds": 180, "management": "external"},
        "rsshub": {"port": 1200, "timeoutSeconds": 30},
        "opencode": {"port": 4096, "timeoutSeconds": 60},
    }

    def __init__(self, path=None, *, root=None, registry=None, watchdog=None, voice_path=None):
        """path 为配置路径；root 为项目根；voice_path 为语音私有配置；registry/watchdog 用于注入。"""
        self.root = Path(root or Path(__file__).resolve().parents[2])
        self.registry = registry if registry is not None else self
        self.watchdog = watchdog
        self.voice = None
        if registry is None:
            self.path = Path(path or os.environ.get("SYNLOVE_SERVICE_CONFIG") or
                             model_config(self.root, "serviceConfig.json"))
            self.data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if self.data.get("version") != 1:
                raise ValueError("serviceConfig.version 必须是 1")
            self.legacy_qq = self.data["services"].pop("qqstate", {})
        if voice_path is not None:
            target = Path(voice_path)
            self.voice = json.loads(target.read_text(encoding="utf-8-sig"))

    def watchdog_config(self):
        """无参数；统一读取守护频率与服务选择，允许注入空配置。"""
        if self.watchdog is not None:
            return dict(self.watchdog)
        configured = getattr(self.registry, "data", {}) or {}
        unified = configured.get("watchdog") if isinstance(configured, dict) else None
        services = configured.get("services", {}) if isinstance(configured, dict) else {}
        projected = []
        if isinstance(services, dict):
            for name, entry in services.items():
                policy = entry.get("watchdog") if isinstance(entry, dict) else None
                if isinstance(policy, dict) and policy.get("enabled", True) is not False:
                    projected.append({"name": str(name), **policy})
        if isinstance(unified, dict) and (unified.get("services") or projected):
            result = dict(unified)
            if not result.get("services"):
                result["services"] = projected
            return result
        path = self.root / "config" / "watchdog.json"
        return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}

    def _watchdog_entries(self):
        """无参数；读取看门狗配置，返回 {name: entry}。"""
        data = self.watchdog_config()
        return {str(row.get("name")): row for row in data.get("services", []) if row.get("name")}

    def watched_services(self):
        """无参数；解析守护目标，禁用条目跳过，外部服务清除本机重启任务。"""
        result = []
        entries = self._watchdog_entries()
        terminal_policy = getattr(self.registry, "data", {}).get("services", {}).get("terminal", {}).get("watchdog", {})
        if ("terminal" not in entries and (self.root / "config/terminalConnection.json").is_file()
                and self.registry.get_service("terminal")["management"] == "managed"
                and terminal_policy.get("enabled", True) is not False):
            entries["terminal"] = {"name": "terminal", "note": "终端与中继服务"}
        console_policy = getattr(self.registry, "data", {}).get("services", {}).get("console", {}).get("watchdog", {})
        if ("console" not in entries and self.registry.get_service("console")["management"] == "managed"
                and console_policy.get("enabled", True) is not False):
            entries["console"] = {"name": "console", "note": "服务器控制台 HTTP 服务"}
        for name, row in entries.items():
            entry = self.get(name)
            if entry.get("management") == "disabled":
                continue
            task = "" if entry.get("management") == "external" else entry.get("task", "")
            restart = name in ("terminal", "console") and entry.get("management") == "managed"
            result.append({**row, **entry, "name": name, "url": entry.get("health", ""),
                           "task": task, "restart": name if restart else ""})
        return result

    def services(self):
        """无参数；返回完整服务配置与健康、计划任务元数据。"""
        names = dict.fromkeys([*getattr(self.registry, "DEFAULTS", {}),
                              *getattr(self.registry, "data", {}).get("services", {}),
                              *self._watchdog_entries()])
        return {name: self.get(name) for name in names}

    def get(self, name):
        """name 为服务名；返回当前目录项，未知服务及错误配置由注册表显式拒绝。"""
        row = self._watchdog_entries().get(name, {})
        registered = (name in getattr(self.registry, "DEFAULTS", {}) or
                      name in getattr(self.registry, "data", {}).get("services", {}))
        if row and not registered:
            url = row.get("url") or ""
            parsed = split_url(url)
            default_port = {"https": 443, "http": 80}.get(parsed.scheme)
            port = row.get("port") or parsed.port or default_port
            return {**row, "port": port, "health": url, "source": "watchdog"}
        service = dict(self.registry.get_service(name))
        path = service.get("healthPath") or "/health"
        health = path
        if not split_url(path).scheme:
            health = service.get("baseURL", "").rstrip("/") + "/" + path.lstrip("/")
        return {**service, "health": health, "task": service.get("task", row.get("task", "")),
                "source": "registry"}

    def port(self, name):
        """name 为服务名；返回已登记端口，错误配置直接上报。"""
        return self.get(name).get("port")

    def health_url(self, name):
        """name 为服务名；返回健康检查地址，错误配置直接上报。"""
        entry = self.get(name)
        if entry.get("health"):
            return entry["health"]
        port = entry.get("port")
        return "http://127.0.0.1:%s/health" % port if port else ""

    def apply_discovered_endpoints(self, payload):
        """payload 含模式、主机、协议和探测结果；仅更新五个允许的端点并原子落盘。"""
        mode, host, protocol = (payload.get(key) for key in ("mode", "host", "protocol"))
        if mode not in ("local", "remote") or protocol not in ("http", "https"):
            raise ValueError("后台模式或协议无效")
        if not isinstance(host, str) or not re.fullmatch(r"[a-zA-Z0-9.:\[\]-]+", host):
            raise ValueError("后台主机格式无效")
        rows = payload.get("results")
        if not isinstance(rows, list) or len(rows) > 5:
            raise ValueError("后台探测结果无效")
        if len({row.get("name") for row in rows if isinstance(row, dict)}) != len(rows):
            raise ValueError("重复或非法探测结果")
        lock = ServiceLease(str(self.path) + ".apply.lock").acquire()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if data.get("version") != 1 or not isinstance(data.get("services"), dict):
                raise ValueError("服务目录无效")
            changed = False
            for row in rows:
                if not isinstance(row, dict) or row.get("name") not in {"tts", "asr", "llm"}:
                    raise ValueError("未知后台服务")
                name = row["name"]
                if name not in data["services"] or not isinstance(row.get("available"), bool):
                    raise ValueError("后台服务未登记或探测状态无效")
                if mode == "remote" and not row["available"]:
                    continue
                current = data["services"][name]
                local = split_url(current.get("baseURL", ""))
                port = row.get("port") if row["available"] else local.port
                if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                    raise ValueError("后台端口无效")
                addr = "[" + host + "]" if ":" in host and not host.startswith("[") else host
                endpoint = f"{protocol if mode == 'remote' else 'http'}://{addr if mode == 'remote' else '127.0.0.1'}:{port}/v1"
                parsed = split_url(endpoint)
                if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                    raise ValueError("后台地址无效")
                next_row = dict(current)
                next_row.update(baseURL=endpoint, management="external" if mode == "remote" else "managed")
                transport = row.get("transport", "") if mode == "remote" else ""
                if transport not in ("", "relay"):
                    raise ValueError("后台传输类型无效")
                capability = row.get("relayCapability") if transport == "relay" else None
                if capability:
                    raise ValueError("中继能力无效")
                for field, value in (("apiKeyRef", "backendService" if mode == "remote" else None),
                                     ("transport", transport), ("relayCapability", capability)):
                    if value:
                        next_row[field] = value
                    else:
                        next_row.pop(field, None)
                if next_row != current:
                    data["services"][name] = next_row
                    changed = True
            if changed:
                AtomicJson.write(self.path, data)
            return {"ok": True, "restartRequired": changed}
        finally:
            lock.close()

    def get_service(self, name):
        """name为已登记服务名；校验并返回副本，拒绝带内嵌凭据或非法协议的地址。"""
        if name in ("reminders", "digest", "video", "crawler", "coding"):
            raise ValueError("该能力已归统一插件服务：" + name)
        defaults = self.DEFAULTS.get(name)
        cfg = ({"baseURL": f"http://127.0.0.1:{defaults['port']}/v1",
                "management": defaults.get("management", "managed"), "timeoutSeconds": defaults["timeoutSeconds"],
                "apiKeyEnv": "SYNLOVE_" + name.upper() + "_API_KEY",
                "healthPath": "/health",
                **{key: value for key, value in defaults.items()
                   if key not in ("port", "management", "timeoutSeconds")}} if defaults else {})
        if name in ("rsshub", "opencode", "plugins", "windows", "modelhub", "console", "terminal"):
            cfg["baseURL"] = cfg["baseURL"].removesuffix("/v1")
        if name == "plugins":
            cfg["notebookDir"] = (str(Path(os.environ["DSH_HOME"]) / "notebook")
                                  if os.environ.get("DSH_HOME") else "runtime/dsh/notebook")
        cfg.update(self.data["services"].get(name, {}))
        if not cfg:
            raise ValueError(f"未知服务 {name}")
        prefix = "SYNLOVE_" + name.upper()
        override = os.environ.get(prefix + "_BASE_URL")
        if override:
            cfg["baseURL"] = override
            cfg["management"] = "external"
        cfg["management"] = os.environ.get(prefix + "_MANAGEMENT", cfg.get("management", "external"))
        cfg["baseURL"] = str(cfg["baseURL"]).rstrip("/")
        url = split_url(cfg["baseURL"])
        if (url.scheme not in ("http", "https") or not url.hostname or
                url.username or url.password or url.query or url.fragment):
            raise ValueError(f"{name} 的 baseURL 必须是无内嵌凭据的 HTTP(S) API 根地址")
        cfg["port"] = url.port or (443 if url.scheme == "https" else 80)
        cfg["host"] = url.hostname
        if cfg["management"] not in ("managed", "external", "disabled"):
            raise ValueError(f"{name}.management 只允许 managed、external 或 disabled")
        if cfg["management"] == "managed" and url.hostname not in ("127.0.0.1", "localhost"):
            raise ValueError(f"{name} 托管服务必须使用回环地址；远程服务请设 external")
        expected_path = "" if name in ("rsshub", "opencode", "plugins", "windows",
                                         "modelhub", "console", "terminal") else "/v1"
        if cfg["management"] == "managed" and (url.scheme != "http" or url.path.rstrip("/") != expected_path):
            raise ValueError(f"{name} 本机托管服务使用 http://回环地址:端口/v1；代理地址请设 external")
        cfg["timeoutSeconds"] = float(cfg.get("timeoutSeconds", 240))
        if not 0 < cfg["timeoutSeconds"] <= 3600:
            raise ValueError(f"{name}.timeoutSeconds 必须在 (0, 3600] 内")
        if not 1 <= float(cfg.get("cacheRetentionDays", 7)) <= 365:
            raise ValueError(f"{name}.cacheRetentionDays必须在1至365天之间")
        if name in ("tts", "asr", "llm") and (not isinstance(cfg.get("model"), str) or not cfg["model"].strip()):
            raise ValueError(f"{name}.model 不能为空")
        if self.voice is not None and name == "asr":
            base = self.voice.get("asrBaseURL", "http://127.0.0.1:18881/v1")
            if base != "http://127.0.0.1:18881/v1":
                raise ValueError("端侧ASR必须使用已登记回环隧道")
            cfg.update(baseURL=base, model=self.voice.get("asrModel", "small"), management="external",
                       dialect="whisper", timeoutSeconds=180, host="127.0.0.1", port=18881)
            cfg["streamingURL"] = self.voice.get("asrStreamingURL", "")
            cfg["streamingEnabled"] = bool(self.voice.get("asrStreamingEnabled", False))
            cfg["streamingTimeoutSeconds"] = self.voice.get("asrStreamingTimeoutSeconds", 60)
        if self.voice is not None and name == "tts":
            cfg["dialect"] = "breeze"
            cfg["streamingPath"] = self.voice.get("ttsStreamingPath", "/audio/speech")
            cfg["streamingEnabled"] = bool(self.voice.get("ttsStreamingEnabled", False))
        return cfg

    def apply_environment(self, env):
        """env 为子进程环境；同步模型客户端和服务归属，外部服务禁用本机显存门控。"""
        cfg = self.get_service("llm")
        env["SYNLOVE_SERVICE_CONFIG"] = str(self.path.resolve())
        env["GEMMA_LOCAL_BASE_URL"] = cfg["baseURL"]
        env["DSH_GEMMA_MODEL"] = str(cfg["model"])
        env["SYNLOVE_LLM_MANAGEMENT"] = cfg["management"]
        env["GEMMA_SERVER_PORT"] = str(cfg["port"])
        env["SYNLOVE_LLM_API_KEY_ENV"] = cfg.get("apiKeyEnv", "")
        env["SYNLOVE_LLM_TIMEOUT_MS"] = str(int(cfg["timeoutSeconds"] * 1000))
        if cfg["management"] == "external":
            env["DSH_GEMMA_MIN_FREE_VRAM_MB"] = "0"
        ca = ServiceTls.resolve_ca(cfg, self.path.resolve().parent.parent)
        if ca:
            env["NODE_EXTRA_CA_CERTS"] = ca
        for name in dict.fromkeys([*self.DEFAULTS, "tts", "asr", "llm"]):
            service = self.get_service(name)
            key = ServiceCredential.resolve_key(service, env)
            if key and service.get("apiKeyEnv"):
                env[service["apiKeyEnv"]] = key
            prefix = "SYNLOVE_" + name.upper()
            env[prefix + "_BASE_URL"] = service["baseURL"]
            env[prefix + "_MANAGEMENT"] = service["management"]
            if name == "session":
                env["SYNLOVE_SESSION_TIMEOUT_MS"] = str(int(service["timeoutSeconds"] * 1000))
            if name == "session":
                mode = str(service.get("mode", "local")).strip().lower()
                if mode not in ("local", "remote"):
                    raise ValueError("session.mode 只允许 local 或 remote")
                env["SYNLOVE_SESSION_MODE"] = mode
        channels = self.get_service("channels")
        env["DSH_CHANNEL_GATEWAY_URL"] = channels["baseURL"].removesuffix("/v1")
        primary = self.get_service("primaryAgent")
        env["SYNLOVE_PRIMARY_AGENT_BASE_URL"] = primary["baseURL"]
        env["SYNLOVE_PRIMARY_AGENT_PORT"] = str(primary["port"])
        observation = self.observation_settings(env)
        env["SYNLOVE_OBSERVATION_MODE"] = observation["mode"]
        if observation["key"]:
            env["SYNLOVE_OBSERVATION_API_KEY"] = observation["key"]
        env["OPENCODE_SERVER_URL"] = self.get_service("opencode")["baseURL"]

    def weixin_database_path(self):
        """返回 Facts 的微信账本路径，兼容旧远程状态服务的数据路径。"""
        path = self.get_service("facts").get("weixinDatabasePath")
        legacy = self.data["services"].get("state", {})
        if not path and legacy.get("mode") == "remote":
            if legacy.get("management", "managed") != "managed" or os.environ.get("SYNLOVE_STATE_BASE_URL"):
                raise ValueError("旧微信外部状态服务需要在 Facts 宿主指定 weixinDatabasePath")
            path = legacy.get("databasePath", "runtime/weixin-state.db")
        return self.root / path if path else None

    def qq_storage(self):
        """解析 Facts 的 QQ 账本路径及一次性 JSON 导入条件。"""
        path = self.get_service("facts").get("qqDatabasePath")
        legacy = self.legacy_qq
        mode = str(legacy.get("mode", "local")).strip().lower()
        if mode not in ("local", "remote"):
            raise ValueError("旧 qqstate.mode 只允许 local 或 remote")
        if mode == "remote" and not path and (
                legacy.get("management", "managed") == "external" or os.environ.get("SYNLOVE_QQSTATE_BASE_URL")):
            raise ValueError("旧 QQ 外部账本需要在 Facts 宿主指定 qqDatabasePath")
        return self.root / (path or legacy.get("databasePath", "runtime/qq-state.db")), mode == "local"

    def observation_settings(self, env=None):
        """env 为启动环境；解析 Facts 观测配置并读取旧配置的数据路径和密钥。"""
        cfg = self.get_service("facts")
        legacy = self.data["services"].get("observation", {})
        mode = str(cfg.get("observationMode", legacy.get("mode", "local"))).strip().lower()
        if mode not in ("local", "remote"):
            raise ValueError("facts.observationMode 只允许 local 或 remote")
        credential = {**legacy, "apiKeyEnv": cfg.get("observationApiKeyEnv",
                          legacy.get("apiKeyEnv", "SYNLOVE_OBSERVATION_API_KEY"))}
        path = cfg.get("observationDatabasePath", legacy.get("databasePath", "runtime/observation.db"))
        return {"mode": mode, "key": ServiceCredential.resolve_key(credential, env),
                "path": (self.root / path).resolve()}

    def apply_model_config(self, config, env=None):
        """config 为已合并的模型配置；仅覆盖 llm.provider 指定的本地能力提供方。"""
        cfg = self.get_service("llm")
        provider = config.get("providers", {}).get(cfg.get("provider", "gemma-local"))
        if provider is not None:
            provider["baseURL"] = cfg["baseURL"]
            key_env = cfg.get("apiKeyEnv") or "SYNLOVE_LLM_API_KEY"
            # Harness/兼容 SDK 要求非空凭据；无鉴权服务使用明确占位值，不复用旧供应商密钥。
            key = ServiceCredential.resolve_key(cfg, env) or "synlove-no-auth"
            provider["apiKeyEnv"] = key_env
            provider["apiKey"] = key
            if cfg.get("api"):
                provider["api"] = cfg["api"]
            models = provider.get("models", [])
            if models:
                provider["models"] = [{**models[0], "id": cfg["model"]}]
            default = config.get("defaultModel", {})
            if default.get("provider") == cfg.get("provider", "gemma-local"):
                default["model"] = cfg["model"]
