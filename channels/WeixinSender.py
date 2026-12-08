"""功能：微信通道发送器，通过 Harness 本机管理口把文本排队进既有 outbox，不重复实现 iLink 协议。

注册参数 base_url 可显式指定；未指定时读取 ServiceCatalog.channels.weixinAdminURL；timeout 默认 20 秒。
失败抛 RuntimeError 并保留管理口返回的原因；不重试、不改道、不伪造成功回执。
"""

from pathlib import Path
from kernel.transport.HttpJson import JsonHttpClient
from kernel.registry.ServiceCatalog import ServiceCatalog


class WeixinSender:
    """微信外发：文本 → Harness outbox → iLink。"""

    def __init__(self, base_url=None, timeout=20.0, root=None):
        """base_url 为可选 Harness 注入口地址；root 为配置根；timeout 为管理动作等待秒数。"""
        if base_url is None:
            base_root = Path(root) if root is not None else Path(__file__).resolve().parents[1]
            base_url = ServiceCatalog(root=base_root).get_service("channels").get("weixinAdminURL")
        if not base_url:
            raise ValueError("channels.weixinAdminURL 未登记")
        self.base_url = str(base_url).rstrip("/")
        self.client = JsonHttpClient(base=self.base_url, timeout=timeout)

    def __call__(self, envelope, text):
        """envelope 为消息、text 为正文；返回投递回执，失败抛 RuntimeError。"""
        body = str(text or "").strip()
        if not body:
            raise RuntimeError("微信正文为空")
        payload = {"text": body[:1000]}
        meta = getattr(envelope, "meta", {}) or {}
        token = str(meta.get("contextToken") or "").strip()
        if token:
            payload["context_token"] = token
        target = str(getattr(envelope, "sender", "") or "").strip()
        if target:
            payload["user_id"] = target
        try:
            value = self.client.request_json("POST", "/admin/send-text", payload)
        except (OSError, ValueError, RuntimeError) as error:
            raise RuntimeError("微信投递失败：" + type(error).__name__)
        status = str(value.get("status") or "")
        if status.startswith("failed"):
            raise RuntimeError("微信投递失败：" + str(value.get("error") or status)[:120])
        return {"ok": True, "channel": "weixin", "id": value.get("outbound_id"),
                "state": status or "queued", "target": value.get("user_id")}
