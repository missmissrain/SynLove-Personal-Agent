"""功能：统一读取通道投递目标，避免业务插件配置被通道调用方直接读取。
实现：仅读取 Channels 私有 config/channelTargets.json；旧来源只经显式离线迁移入口导入。
注册参数：root 为个人代理根目录；目标文件固定在 Channels 私有配置目录。
"""

import json
from pathlib import Path


class ChannelTargetConfig:
    """Channels 服务拥有的投递目标配置读取器。"""

    def __init__(self, root):
        """root 为项目根；定位唯一 Channels 投递目标配置。"""
        self.root = Path(root)
        self.path = self.root / "config" / "channelTargets.json"

    def read(self, channel="qq"):
        """channel 为通道名；返回该通道的目标与投递选项，缺失时返回空字典。"""
        name = str(channel or "").strip().lower()
        if not name:
            raise ValueError("通道名不能为空")
        body = self._load(self.path)
        if body is None or name not in body:
            return {}
        fields = self._fields(body[name])
        if not fields:
            raise ValueError("Channels 投递目标配置无效：" + name)
        return fields

    @staticmethod
    def _load(path):
        """path 为 JSON 配置路径；缺失返回 None，损坏或类型错误时显式失败。"""
        try:
            value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return None
        if not isinstance(value, dict):
            raise ValueError("Channels 投递目标配置必须为 JSON 对象")
        return value

    @staticmethod
    def _fields(value):
        """value 为通道配置对象；过滤为稳定的目标字段，避免把插件配置泄漏给发送器。"""
        if not isinstance(value, dict):
            return {}
        target = str(value.get("userOpenid") or value.get("target") or "").strip()
        if not target:
            return {}
        fallback = value.get("allowWakeupFallback", True)
        if type(fallback) is not bool:
            raise ValueError("Channels 召回选项必须为布尔值")
        return {
            "userOpenid": target,
            "allowWakeupFallback": fallback,
        }
