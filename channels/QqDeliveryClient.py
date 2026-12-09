"""功能：向本机通道服务提交 QQ 推送。注册参数：target 为接收人，allow_wakeup 默认开启召回。
实现：经统一出站接口，只有确认收到 QQ 消息编号才返回成功。地址由 SYNLOVE_MESSAGE_URL 覆盖。
"""

import os
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import JsonHttpClient


class QqDeliveryClient:
    """新闻、提醒和手动通知共用的通道客户端。"""

    def __init__(self, target, allow_wakeup=True, root=None):
        """target 为收件人，allow_wakeup 指定是否允许召回，root 为所属项目根。"""
        self.target = target
        self.allow_wakeup = bool(allow_wakeup)
        registry = ServiceCatalog(root=Path(root)) if root is not None else ServiceCatalog()
        base = os.environ.get("SYNLOVE_MESSAGE_URL") or registry.get_service("channels")["baseURL"]
        self.http = JsonHttpClient(base=base.rstrip("/").removesuffix("/v1"), timeout=85)

    def push(self, text):
        """text 为正文；从统一回执提取 QQ 编号及状态。"""
        value = self.http.request_json("POST", "/v1/outbound", {
            "channel": "qq", "target": self.target, "text": text,
            "meta": {"officialQq": True, "allowWakeupFallback": self.allow_wakeup},
        })
        result = value.get("dispatch") or {}
        if result.get("ok") is True and result.get("state") == "delivered" and result.get("id"):
            return result
        return {"ok": False, "detail": value.get("error") or "QQ 未返回成功投递回执"}
