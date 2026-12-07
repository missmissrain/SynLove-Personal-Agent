"""功能：通道投递统一出口，消息信封与终端通知共用四态回执。
实现：仅调用注入的所属发送器或终端网关；未知成功状态保留待确认，不推断送达。
注册参数：root 为仓库根；terminal/qq_sender 为兼容适配；senders 为信封发送器；
timeout 默认45秒。不自动重试、不切换通道；持久入队幂等由事实服务提供。
"""

from pathlib import Path
from channels.MessageEnvelope import MessageEnvelope


class NotificationRelay:
    """通知投递的唯一入口；只负责路由与状态归一，不生成文案。"""

    STATES = ("queued", "delivered", "pending", "failed")

    def __init__(self, root, terminal=None, qq_sender=None, timeout=45, senders=None, notifications=None):
        """root 为仓库根；terminal/qq_sender/senders 可注入；timeout 为终端等待秒数。"""
        self.root = Path(root).resolve()
        self.timeout = int(timeout)
        self._terminal = terminal
        self._qq_sender = qq_sender
        self.senders = dict(senders or {})
        self.notifications = notifications

    def enqueue(self, text, key):
        """text为后台结果，key为稳定业务键；经Facts持久入队，不宣称平台已送达。"""
        if self.notifications is None:
            from facts.NotificationClient import NotificationClient
            self.notifications = NotificationClient(self.root)
        ident = self.notifications.enqueue(text, key)
        return {"ok": True, "state": "queued", "id": ident}

    def terminal(self):
        """无参数；懒加载终端指令网关。"""
        if self._terminal is None:
            from kernel.terminal.TerminalGateway import TerminalGateway
            self._terminal = TerminalGateway(self.root, timeout=self.timeout)
        return self._terminal

    def send_envelope(self, envelope, text):
        """envelope 为信封；text 为正文；保留元数据供发送器判断回复方式。"""
        channel, target = envelope.channel, envelope.sender
        if not isinstance(text, str) or not text.strip():
            return self._receipt("failed", channel, "正文为空", target=target)
        sender = self.senders.get(channel)
        try:
            if sender is not None:
                value = sender(envelope, text)
            elif channel == "qq" and self._qq_sender is not None:
                value = self._qq_sender(target, {"kind": envelope.meta.get("kind", "text"), "text": text})
                value = {"ok": value, "state": "queued"} if isinstance(value, bool) else value
            else:
                raise RuntimeError("未配置通道发送器：" + channel)
            return self._normalize(channel, target, value)
        except Exception as error:
            return self._receipt("failed", channel, str(error)[:160], target=target)

    def send(self, channel, target, text, kind="text", extra=None):
        """channel 为通道；target/text/kind/extra 为目标、正文、类型和元数据。"""
        if not isinstance(text, str) or not text.strip():
            return self._receipt("failed", channel, "正文为空")
        if channel == "update":
            return self._receipt("pending", channel, "等待用户在系统弹窗确认", target=target)
        if channel != "terminal":
            if channel not in ("qq", "weixin", "voice", "test"):
                return self._receipt("failed", channel, "未知通道：" + str(channel))
            return self.send_envelope(MessageEnvelope(channel, sender=target,
                                      meta={**(extra or {}), "kind": kind}), text)
        try:
            value = self.terminal().dispatch(target, "notices", {**(extra or {}),
                                               "action": "post", "kind": kind, "text": text})
            return self._normalize(channel, target, value)
        except Exception as error:
            return self._receipt("failed", channel, str(error)[:160], target=target)

    def _normalize(self, channel, target, value):
        """channel/target 为目标；value 为原回执，不能将非空失败字典当成功。"""
        if not isinstance(value, dict) or value.get("ok") is not True or value.get("state") == "failed":
            detail = str(value.get("error") or value.get("detail") or "投递被拒绝") if isinstance(value, dict) else "发送器回执无效"
            return self._receipt("failed", channel, detail[:160], target=target)
        state = value.get("state")
        if value.get("pending"):
            state = "pending"
        elif state not in self.STATES:
            state = "delivered" if value.get("delivered") is True or state == "spoken" else "pending"
        return {**value, **self._receipt(state, channel, target=value.get("target") or target)}

    def _receipt(self, state, channel, detail="", **extra):
        """state 为四态之一；返回统一回执结构。"""
        return {"ok": state != "failed", "state": state, "channel": channel,
                **({"detail": detail} if detail else {}), **extra}
