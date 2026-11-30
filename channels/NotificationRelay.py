"""功能：主动通知的统一出口——QQ 队列、终端通知、更新提醒共用同一套四态回执。

实现：终端走 kernel.terminal.TerminalGateway 的 notices 指令；QQ 通过注入的发送函数入队；
     更新提醒由终端在安装包就绪后自行弹窗，这里只返回 pending。
     回执统一为 queued / delivered / pending / failed，调用方不需要理解各通道差异。
注册参数：root 为仓库根；terminal/qq_sender 可注入（便于测试）；
         默认 timeout 45 秒；未配置 QQ 发送器时明确返回 failed 而不是静默丢弃。
"""

from pathlib import Path


class NotificationRelay:
    """通知投递的唯一入口；只负责路由与状态归一，不生成文案。"""

    STATES = ("queued", "delivered", "pending", "failed")

    def __init__(self, root, terminal=None, qq_sender=None, timeout=45):
        """root 为仓库根；terminal 为指令网关；qq_sender 为入队函数；timeout 为等待秒数。"""
        self.root = Path(root).resolve()
        self.timeout = int(timeout)
        self._terminal = terminal
        self._qq_sender = qq_sender

    def terminal(self):
        """无参数；懒加载终端指令网关。"""
        if self._terminal is None:
            from kernel.terminal.TerminalGateway import TerminalGateway
            self._terminal = TerminalGateway(self.root, timeout=self.timeout)
        return self._terminal

    def send(self, channel, target, text, kind="text", extra=None):
        """channel 为 qq/terminal/update；target 为会话或设备；text 为正文。

        kind 为内容类型（text/media）；extra 为附加字段；返回统一回执字典。
        """
        if not isinstance(text, str) or not text.strip():
            return self._receipt("failed", channel, "正文为空")
        if channel == "terminal":
            return self._send_terminal(target, text, kind, extra or {})
        if channel == "qq":
            return self._send_qq(target, text, kind)
        if channel == "update":
            return self._receipt("pending", channel, "等待用户在系统弹窗确认",
                                 target=target)
        return self._receipt("failed", channel, "未知通道：" + str(channel))

    def _send_terminal(self, device, text, kind, extra):
        """device 为设备 ID；text/kind/extra 为通知内容；返回归一化回执。"""
        payload = {"action": "post", "kind": kind, "text": text}
        payload.update(extra)
        try:
            reply = self.terminal().dispatch(device, "notices", payload)
        except Exception as error:  # noqa: BLE001
            return self._receipt("failed", "terminal", str(error)[:160], target=device)
        if reply.get("pending"):
            return self._receipt("pending", "terminal", "终端尚未确认", target=device)
        if not reply.get("ok"):
            return self._receipt("failed", "terminal", str(reply.get("error") or "")[:160],
                                 target=device)
        return self._receipt("delivered", "terminal", "", target=device)

    def _send_qq(self, target, text, kind):
        """target 为会话/用户；text/kind 为内容；返回入队回执。"""
        if self._qq_sender is None:
            return self._receipt("failed", "qq", "未配置 QQ 发送器", target=target)
        try:
            queued = self._qq_sender(target, {"kind": kind, "text": text})
        except Exception as error:  # noqa: BLE001
            return self._receipt("failed", "qq", str(error)[:160], target=target)
        if not queued:
            return self._receipt("failed", "qq", "入队被拒绝", target=target)
        return self._receipt("queued", "qq", "", target=target)

    def _receipt(self, state, channel, detail="", **extra):
        """state 为四态之一；返回统一回执结构。"""
        receipt = {"ok": state != "failed", "state": state, "channel": channel}
        if detail:
            receipt["detail"] = detail
        receipt.update(extra)
        return receipt
