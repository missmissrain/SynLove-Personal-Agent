"""功能：模型服务统一路由入口。
实现：从 ServiceCatalog 解析 LLM/TTS/ASR 服务，模型加载只交独立 ModelHub；不持有模型权重、不复制凭据。
注册参数：registry 为 ServiceCatalog 实例，可注入测试替身；name 只允许 llm/tts/asr。
"""
from kernel.registry.ServiceCatalog import ServiceCatalog
from services.ModelHubGateway import ModelHubGateway
from kernel.transport.ServiceClient import ServiceClient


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

    def manager(self, client_factory=None):
        """无参数；返回独立 8810 ModelHub 管理网关，业务不旁路模型生命周期。"""
        config = self.registry.get_service("modelhub")
        return ModelHubGateway(config, client_factory=client_factory)

    def ensure_service(self, name, idle_seconds=300, max_chars=120, model=None):
        """name 为 llm/tts/asr；可选参数保留调用契约，加载只请求独立 Models 服务。"""
        service = self.service(name)
        if service.get("management") == "disabled":
            raise RuntimeError("模型服务已禁用：" + name)
        if service.get("management") == "external":
            return {"ok": True, "state": "external"}
        if not service.get("management"):
            # 嵌入式测试配置只声明参数，不允许在业务进程补拉模型。
            return {"ok": True, "state": "unmanaged"}
        manager = self.registry.get_service("modelhub")
        if not isinstance(manager, dict) or not manager.get("baseURL"):
            raise RuntimeError("modelhub.baseURL 未登记，禁止业务进程自行启动模型")
        result = self.manager().load(name)
        if result.get("ok") is not True:
            raise RuntimeError("ModelHub 未能就绪：" + str(result.get("error") or result))
        return result

    def snapshot(self):
        """无参数；返回脱敏模型路由快照，不包含地址凭据正文。"""
        return {name: {key: value for key, value in self.service(name).items()
                       if key in ("model", "provider", "management", "dialect", "transport")}
                for name in self.SERVICES}
