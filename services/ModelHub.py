"""功能：模型服务统一路由入口。
实现：从 ServiceCatalog 解析 LLM/TTS/ASR 服务，统一构造 ServiceClient 与本机生命周期对象；不持有模型权重、不复制凭据。
注册参数：registry 为 ServiceCatalog 实例，可注入测试替身；name 只允许 llm/tts/asr。
"""
from kernel.registry.ServiceCatalog import ServiceCatalog
from services.ProjectPaths import model_config
from services.LocalServiceLifecycle import LocalServiceLifecycle
from services.ModelHubGateway import ModelHubGateway
from services.ServiceClient import ServiceClient
import json
from pathlib import Path


class ModelHub:
    """模型服务的唯一业务路由门面。"""

    SERVICES = ("llm", "tts", "asr")

    def __init__(self, registry=None, client_factory=None):
        """registry 为统一服务目录；client_factory 仅用于隔离测试注入。"""
        self.registry = registry or ServiceCatalog()
        self.client_factory = client_factory or ServiceClient

    def service(self, name):
        """name 为模型服务名；返回已登记配置，未知服务明确拒绝。"""
        if name not in self.SERVICES:
            raise ValueError("未知模型服务：" + str(name))
        cfg = self.registry.get_service(name)
        if not isinstance(cfg, dict):
            raise ValueError("模型服务配置不是对象：" + name)
        return cfg

    def client(self, name, overrides=None):
        """name 为模型服务名；overrides 为本次请求的非持久化参数覆盖；返回统一客户端。"""
        config = dict(self.service(name))
        if overrides:
            config.update(dict(overrides))
        return self.client_factory(config)

    def lifecycle(self, name):
        """name 为 tts/asr/llm；返回统一本机生命周期对象，external 不会本地拉起。"""
        return LocalServiceLifecycle(name, self.service(name))

    def manager(self, client_factory=None):
        """无参数；返回独立 8810 ModelHub 管理网关，业务不旁路模型生命周期。"""
        config = self.registry.get_service("modelhub")
        return ModelHubGateway(config, client_factory=client_factory)

    def ensure_service(self, name, idle_seconds=300, max_chars=120, model=None):
        """name 为 llm/tts/asr；优先请求独立 ModelHub 加载，缺少管理登记时才使用本机生命周期。"""
        service = self.service(name)
        try:
            manager_config = self.registry.get_service("modelhub")
        except (AttributeError, KeyError, ValueError):
            manager_config = None
        data = getattr(self.registry, "data", None)
        manager_configured = not isinstance(data, dict) or "modelhub" in data.get("services", {})
        if manager_config and manager_config.get("baseURL") and manager_configured and service.get("management") == "external":
            result = self.manager().load(name)
            if result.get("ok") is not True:
                raise RuntimeError("ModelHub 未能就绪：" + str(result.get("error") or result))
            return result
        if not service.get("management"):
            # 轻量测试/嵌入调用方只提供模型参数时，不猜测本机进程或远端地址。
            return {"ok": True, "state": "unmanaged"}
        return self.lifecycle(name).ensure_service(idle_seconds, max_chars, model)

    def snapshot(self):
        """无参数；返回脱敏模型路由快照，不包含地址凭据正文。"""
        return {name: {key: value for key, value in self.service(name).items()
                       if key in ("model", "provider", "management", "dialect", "transport")}
                for name in self.SERVICES}

    def failover_configs(self, name):
        """name 为模型服务名；返回主路由后按 modelConfig.failover 排列的脱敏配置列表。"""
        primary = dict(self.service(name))
        if name != "llm":
            return [primary]
        root = getattr(self.registry, "root", None)
        if root is None:
            return [primary]
        try:
            path = model_config(Path(root), "modelConfig.json")
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, FileNotFoundError):
            return [primary]
        failover = data.get("failover") or {}
        if failover.get("enabled") is not True:
            return [primary]
        result, seen = [primary], {(primary.get("baseURL"), primary.get("model"))}
        providers = data.get("providers") or {}
        for route in failover.get("order") or []:
            provider_id, model_id = route.get("provider"), route.get("model")
            provider = providers.get(provider_id) or {}
            base = provider.get("baseURL")
            if not base or not model_id or (base, model_id) in seen:
                continue
            cfg = {**primary, "provider": provider_id, "model": model_id,
                   "baseURL": base, "api": provider.get("api", primary.get("api")),
                   "apiKeyEnv": provider.get("apiKeyEnv", primary.get("apiKeyEnv", ""))}
            if provider.get("apiKeyRef"):
                cfg["apiKeyRef"] = provider["apiKeyRef"]
            result.append(cfg)
            seen.add((base, model_id))
        return result

    def clients(self, name):
        """name 为模型服务名；按统一 failover 顺序返回客户端列表。"""
        return [self.client_factory(cfg) for cfg in self.failover_configs(name)]

    def chat(self, payload):
        """payload 为 LLM 请求；按登记顺序尝试路由，全部失败才抛出最后错误。"""
        last = None
        for client in self.clients("llm"):
            try:
                return client.chat(payload)
            except Exception as error:  # noqa: BLE001
                last = error
        if last is not None:
            raise last
        raise RuntimeError("没有可用的 LLM 路由")
