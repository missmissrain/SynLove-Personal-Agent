"""功能：统一读取通道投递目标，避免业务插件配置被通道调用方直接读取。
实现：优先读取 config/channelTargets.json，迁移期兼容旧新闻配置和环境变量；不连接数据库。
注册参数：root 为个人代理根目录；path 为可选目标配置路径；allow_legacy 默认开启用于一次性迁移。
"""

import json
import os
from pathlib import Path


class ChannelTargetConfig:
    """Channels 服务拥有的投递目标配置读取器。"""

    def __init__(self, root, path=None, allow_legacy=True):
        """root 为项目根；path 为独立目标配置；allow_legacy 控制迁移期旧配置只读回退。"""
        self.root = Path(root)
        self.path = Path(path) if path else self.root / "config" / "channelTargets.json"
        self.allow_legacy = bool(allow_legacy)

    def read(self, channel="qq"):
        """channel 为通道名；返回该通道的目标与投递选项，缺失时返回空字典。"""
        name = str(channel or "").strip().lower()
        if not name:
            raise ValueError("通道名不能为空")
        body = self._load(self.path)
        if body is not None:
            return self._fields(body.get(name))
        if self.allow_legacy:
            legacy = self._load(self.root / "newsDigest" / "config" / "newsDigest.json")
            if legacy is not None:
                return self._fields((legacy.get("push") or {}) if name == "qq" else None)
        if name == "qq":
            target = os.environ.get("QQ_OWNER_OPENID", "").strip()
            return {"userOpenid": target, "allowWakeupFallback": True} if target else {}
        return {}

    @staticmethod
    def _load(path):
        """path 为 JSON 配置路径；读取合法对象，文件不存在或格式错误时返回 None。"""
        try:
            value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        return value if isinstance(value, dict) else None

    @staticmethod
    def _fields(value):
        """value 为通道配置对象；过滤为稳定的目标字段，避免把插件配置泄漏给发送器。"""
        if not isinstance(value, dict):
            return {}
        target = str(value.get("userOpenid") or value.get("target") or "").strip()
        if not target:
            return {}
        return {
            "userOpenid": target,
            "allowWakeupFallback": bool(value.get("allowWakeupFallback", True)),
        }
