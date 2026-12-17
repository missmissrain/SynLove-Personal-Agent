"""功能：校验 Core 使用的语言模型路由。

实现：Core 只允许通过 Models 服务使用千问模型；语音合成等其他服务的 provider 不受本策略影响。
注册参数：允许的 provider 默认为 qwen，可通过构造参数显式传入。
"""

from __future__ import annotations


class CoreModelPolicy:
    """Core 模型策略与故障转移链校验器。"""

    def __init__(self, allowed_provider: str = "qwen") -> None:
        """传入允许的 Core provider；默认只允许千问。"""
        self.allowed_provider = allowed_provider

    def validate_config(self, config: dict) -> dict:
        """传入 Models 启动配置；校验默认模型和故障转移链并返回原配置。"""
        default = config.get("defaultModel") or {}
        self._validate_candidate(default, "defaultModel")
        failover = config.get("failover") or {}
        order = failover.get("order") or []
        for index, candidate in enumerate(order):
            self._validate_failover_candidate(candidate, f"failover.order[{index}]")
        return config

    def _validate_candidate(self, candidate: dict, name: str) -> None:
        """传入一个 provider/model 候选；拒绝缺失或非千问 provider。"""
        provider = str(candidate.get("provider") or "").strip()
        model = str(candidate.get("model") or "").strip()
        if provider != self.allowed_provider:
            raise ValueError(f"Core 仅允许 {self.allowed_provider} 模型，{name}={provider or '空'}")
        if not model:
            raise ValueError(f"Core 模型不能为空：{name}")

    def _validate_failover_candidate(self, candidate: dict, name: str) -> None:
        """传入故障转移候选；禁止火山模型，允许其他已登记路由保持兼容。"""
        provider = str(candidate.get("provider") or "").strip()
        model = str(candidate.get("model") or "").strip()
        if provider == "volcengine":
            raise ValueError(f"Core 禁止火山故障转移模型：{name}")
        if not provider or not model:
            raise ValueError(f"Core 故障转移模型不完整：{name}")
