"""功能：访问独立 8810 ModelHub 的模型生命周期管理接口。

实现：只通过 kernel.transport.JsonHttpClient 调用健康、状态、加载、卸载和同伴让位接口；
不读取模型配置、不保存权重、不在业务层拼接裸 HTTP。
注册参数：config 为 ServiceCatalog 的 modelhub 配置；client_factory 可注入测试客户端。
"""

import base64
import time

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
        self.cooldowns = {}
        self.last_errors = []

    def health(self):
        """无参数；读取 ModelHub 轻量健康状态，不唤醒任何模型。"""
        return self.client.request_json("GET", "/health", limit=128 * 1024)

    def status(self):
        """无参数；读取显存、租约和模型目录状态。"""
        return self.client.request_json("GET", "/v1/gpu/status", limit=2 * 1024 * 1024)

    def models(self):
        """无参数；从 Models 服务读取脱敏模型目录和默认模型。"""
        return self.client.request_json("GET", "/v1/config/models", limit=256 * 1024)

    def harness_bootstrap(self):
        """无参数；只供本机 Core 启动时读取 provider 定义及托管凭据。"""
        return self.client.request_json("GET", "/v1/config/harness-bootstrap", limit=512 * 1024)

    def set_default(self, provider, model):
        """provider/model 为已登记模型标识；请求 Models 服务验证并保存默认模型。"""
        return self.client.request_json("POST", "/v1/config/default",
                                        {"provider": provider, "model": model}, limit=64 * 1024)

    def failover(self):
        """无参数；读取已登记的默认候选与故障转移顺序，不返回密钥。"""
        return self.client.request_json("GET", "/v1/config/failover", limit=64 * 1024)

    def infer(self, provider, model, prompt, text, raw=None, max_tokens=None):
        """provider/model 为已登记候选；prompt/text/raw 为输入，max_tokens 为可选输出上限。"""
        body = {"provider": provider, "model": model, "prompt": prompt, "text": text}
        if raw is not None:
            body["imageBase64"] = base64.b64encode(raw).decode("ascii")
        if max_tokens is not None:
            if type(max_tokens) is not int or not 1 <= max_tokens <= 32768:
                raise ValueError("模型输出预算无效")
            body["maxTokens"] = max_tokens
        return self.client.request_json("POST", "/v1/config/infer", body,
                                        timeout=300 if max_tokens is not None else 70,
                                        limit=1024 * 1024)

    def infer_candidates(self, prompt, text, raw=None, before_request=None, validate=None, max_tokens=None):
        """prompt/text/raw 为输入；before_request 控制预算，validate 校验输出，max_tokens 限制生成。"""
        if max_tokens is not None and (type(max_tokens) is not int or not 1 <= max_tokens <= 32768):
            raise ValueError("模型输出预算无效")
        config = self.failover()
        rows = [config.get("default") or {}]
        if config.get("enabled"):
            rows += [dict(zip(("provider", "model"), item.split("/", 1)))
                     for item in config.get("order") or [] if "/" in item]
        self.last_errors = []
        seen = set()
        for row in rows:
            name, model = row["provider"], row["model"]
            identity = (name, model)
            if identity in seen or self.cooldowns.get(identity, 0) > time.monotonic():
                continue
            seen.add(identity)
            if before_request is not None and not before_request():
                break
            try:
                options = {"max_tokens": max_tokens} if max_tokens is not None else {}
                value = self.infer(name, model, prompt, text, raw, **options)["text"]
                if not isinstance(value, str) or not value.strip():
                    raise ValueError("模型返回空文本")
                return {"value": validate(value) if validate else value,
                        "provider": name, "model": model}
            except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
                self.last_errors.append({"provider": name, "model": model,
                                         "errorType": type(error).__name__,
                                         "httpStatus": getattr(error, "code", None)})
                self.cooldowns[identity] = time.monotonic() + 600
        raise RuntimeError("模型候选暂无可用结果")

    def load(self, model):
        """model 为已登记模型名；请求 ModelHub 按登记表加载或确认懒加载。"""
        return self.client.request_json("POST", "/v1/gpu/load", {"model": str(model)},
                                        timeout=90, limit=256 * 1024)

    def unload(self, model):
        """model 为已登记模型名；请求安全卸载，不终止未知进程。"""
        return self.client.request_json("POST", "/v1/gpu/unload", {"model": str(model)},
                                        timeout=30, limit=256 * 1024)

    def release_peers(self, target):
        """target 为当前目标模型；请求 ModelHub 协调可让位的同伴。"""
        return self.client.request_json("POST", "/v1/gpu/release-peers",
                                        {"target": str(target)}, timeout=30, limit=256 * 1024)
