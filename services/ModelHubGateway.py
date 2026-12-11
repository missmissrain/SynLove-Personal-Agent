"""功能：访问独立 8810 ModelHub 的模型生命周期管理接口。

实现：只通过 kernel.transport.JsonHttpClient 调用健康、状态、加载、卸载和同伴让位接口；
不读取模型配置、不保存权重、不在业务层拼接裸 HTTP。
注册参数：config 为 ServiceCatalog 的 modelhub 配置；client_factory 可注入测试客户端。
"""

from kernel.transport.HttpJson import JsonHttpClient


class ModelHubGateway:
    """personal-agent 到 Backend Service ModelHub 的唯一管理出口。"""

    def __init__(self, config, client_factory=None):
        """config 为已校验的 modelhub 服务项；client_factory 用于测试替身。"""
        self.config = dict(config)
        factory = client_factory or JsonHttpClient
        self.client = factory(self.config["baseURL"],
                              timeout=self.config.get("timeoutSeconds", 30),
                              limit=2 * 1024 * 1024, proxy=False, redirect=False)

    def health(self):
        """无参数；读取 ModelHub 轻量健康状态，不唤醒任何模型。"""
        return self.client.request_json("GET", "/health", limit=128 * 1024)

    def status(self):
        """无参数；读取显存、租约和模型目录状态。"""
        return self.client.request_json("GET", "/v1/gpu/status", limit=2 * 1024 * 1024)

    def models(self):
        """无参数；从 Models 服务读取脱敏模型目录和默认模型。"""
        return self.client.request_json("GET", "/v1/config/models", limit=256 * 1024)

    def set_default(self, provider, model):
        """provider/model 为已登记模型标识；请求 Models 服务验证并保存默认模型。"""
        return self.client.request_json("POST", "/v1/config/default",
                                        {"provider": provider, "model": model}, limit=64 * 1024)

    def load(self, model):
        """model 为已登记模型名；请求 ModelHub 按登记表加载或确认懒加载。"""
        return self.client.request_json("POST", "/v1/gpu/load", {"model": str(model)},
                                        timeout=30, limit=256 * 1024)

    def unload(self, model):
        """model 为已登记模型名；请求安全卸载，不终止未知进程。"""
        return self.client.request_json("POST", "/v1/gpu/unload", {"model": str(model)},
                                        timeout=30, limit=256 * 1024)

    def release_peers(self, target):
        """target 为当前目标模型；请求 ModelHub 协调可让位的同伴。"""
        return self.client.request_json("POST", "/v1/gpu/release-peers",
                                        {"target": str(target)}, timeout=30, limit=256 * 1024)
