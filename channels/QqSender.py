"""功能：QQ信封发送适配器，被动回复经Channels唯一协议进程，主动通知经持久队列。

注册参数root为项目根；notifications为Facts持久通知客户端，wakeup为接收唤醒回调；
被动回复最多 1000 字，主动消息最多 160 字。失败抛 RuntimeError，不重试、不降级。
"""
import time
import uuid
import re
from pathlib import Path

from channels.connectors.ConnectorProcess import ConnectorProcess
from channels.OfficialQqSender import OfficialQqSender
from channels.ChannelTargetConfig import ChannelTargetConfig
from facts.NotificationClient import NotificationClient


class QqSender:
    """把文本投递到 QQ：优先被动回复，没有 msgId 时退回主动消息。"""

    def __init__(self, root=None, notifications=None, wakeup=None):
        """root为服务根；notifications/wakeup为持久通知队列客户端与唤醒回调。"""
        self.root = Path(root or Path(__file__).resolve().parents[1]).resolve()
        self.notifications = notifications
        self.wakeup = wakeup

    def __call__(self, envelope, text):
        """envelope 为消息、text 为正文；返回 {ok, id}，失败抛 RuntimeError。"""
        if not isinstance(text, str) or not text.strip():
            raise RuntimeError("QQ 发送正文为空")
        meta = getattr(envelope, "meta", {}) or {}
        target = str(getattr(envelope, "sender", "") or "").strip()
        if meta.get("officialQq") is True:
            if not target:
                raise RuntimeError("QQ 直接投递缺少通道配置或接收人")
            return OfficialQqSender(self.root, target, meta.get("allowWakeupFallback", True)).push(text)
        msg_id = str(meta.get("msgId") or "").strip()
        if msg_id:
            return self._reply_passive(meta, target, msg_id, text)
        return self._send_initiative(target, text, meta.get("deliveryId"), meta.get("deliveryExpiry"))

    def _reply_passive(self, meta, target, msg_id, text):
        """meta/target/msg_id/text 为被动回复参数；返回回执，失败抛 RuntimeError。"""
        body = {"text": text.strip()[:1000], "msgId": msg_id, "sentParts": [],
                "target": meta.get("target") or {"userOpenid": target}}
        try:
            reply = ConnectorProcess.for_root(self.root).call("qq.send_text", body, uuid.uuid4().hex)
            if not reply.get("ok") or not isinstance(reply.get("value"), dict):
                raise RuntimeError("QQ协议回执无效")
            value = reply["value"]
        except (OSError, ValueError, RuntimeError) as error:
            raise RuntimeError("QQ 被动回复失败：" + type(error).__name__)
        if not value.get("ok"):
            raise RuntimeError("QQ 被动回复失败：" + str(value.get("error") or "")[:120])
        return {"ok": True, "channel": "qq", "id": msg_id, "mode": "passive",
                "state": value.get("state") or ("delivered" if value.get("id") else "pending")}

    def _send_initiative(self, target, text, ident=None, expires=None):
        """target/text 为收件人与正文；ident/expires 可沿用主动计划的幂等键与时效。"""
        key = ident or uuid.uuid4().hex
        if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
            raise RuntimeError("QQ 主动通知标识无效")
        deadline = expires if expires is not None else time.time() + 150
        if type(deadline) not in (int, float) or not time.time() < deadline <= time.time() + 180:
            raise RuntimeError("QQ 主动通知已过期或期限无效")
        owner = ChannelTargetConfig(self.root).read("qq").get("userOpenid", "")
        if not owner or (target and target != owner):
            raise RuntimeError("QQ 主动通知接收人未配置或与指定目标不符")
        store = self.notifications or NotificationClient(self.root)
        try:
            queued = store.enqueue(text.strip()[:160], "screenInitiative:" + key)
        except (OSError, ValueError, RuntimeError) as error:
            raise RuntimeError("QQ 投递失败：" + type(error).__name__)
        if not isinstance(queued, str) or not queued:
            raise RuntimeError("Facts 未确认主动通知已入队")
        if self.wakeup is not None:
            try:
                self.wakeup()
            except Exception:
                # 已有持久入队回执；唤醒失败由接收线程的周期轮询补偿。
                pass
        return {"ok": True, "channel": "qq", "id": queued,
                "deliveryId": key, "mode": "active", "state": "queued"}
