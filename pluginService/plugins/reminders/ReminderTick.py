"""功能：提醒插件的到期调度与统一通知投递。

实现：只通过提醒插件的 fire_due 扫描所属仓储，投递统一交给 Channels.NotificationRelay；
旧入口可注入 sender 做兼容测试，不直接访问 SQL 或具体 QQ 协议。
注册参数：root 为项目根；app、relay、sender 可注入；clock 由插件实例管理。
"""

import json
import os
import time
from pathlib import Path

from channels.NotificationRelay import NotificationRelay
from channels.QqDeliveryClient import QqDeliveryClient
from pluginService.service.PluginServiceApp import PluginServiceApp


class ReminderTick:
    """提醒到期执行的服务适配器；业务规则归 reminders 插件，出站归 Channels。"""

    def __init__(self, root=None, app=None, relay=None, sender=None):
        """root 为项目根；app 为插件应用；relay 为通知出口；sender 为旧测试回调。"""
        self.root = Path(root) if root else Path(__file__).resolve().parents[3]
        self.app = app or PluginServiceApp(self.root / "pluginService")
        self.relay = relay
        self.sender = sender

    def fire_due(self):
        """无参数；扫描并投递到期提醒，成功后由插件推进记录，返回成功数量。"""
        if not hasattr(self.app, "_plugin"):
            return self._fire_compat()
        plugin = self.app._plugin(self.app.loader.get("reminders"))
        return plugin.fire_due(self._deliver)

    def _fire_compat(self):
        """无参数；为旧注入应用提供动作接口兼容，仍复用统一投递适配器。"""
        now_ts = time.time()
        now = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts))
        rows = self.app.invoke("reminders", "pending", {"now": now})
        sent = 0
        for key, text, _, daily in rows:
            result = self._deliver(text, key, now_ts + 180)
            if not isinstance(result, dict) or result.get("ok") is not True:
                continue
            next_at = (time.strftime("%Y-%m-%d", time.localtime(now_ts + 86400))
                       + " " + daily + ":00") if daily else None
            self.app.invoke("reminders", "complete", {"id": key, "now": now, "nextAt": next_at})
            sent += 1
        return sent

    def _deliver(self, text, key, expires):
        """text 为提醒正文；key 为提醒 ID；expires 为投递回执有效期。"""
        if self.sender is not None:
            try:
                value = self.sender(text, key, expires)
            except TypeError:
                value = self.sender(text)
            return value if isinstance(value, dict) else {"ok": bool(value), "state": "queued"}
        target, allow_wakeup = self._target()
        if not target:
            return {"ok": False, "state": "failed", "detail": "未配置提醒 QQ 收件人"}
        relay = self.relay or NotificationRelay(self.root, qq_sender=self._qq_sender(allow_wakeup))
        return relay.send("qq", target, text, kind="reminder",
                          extra={"deliveryId": f"reminder:{key}", "deliveryExpiry": expires})

    def _qq_sender(self, allow_wakeup):
        """allow_wakeup 为是否允许唤醒；返回 Relay 所需的统一 QQ 适配器。"""
        client = QqDeliveryClient(self._target()[0], allow_wakeup)
        return lambda target, payload: client.push(payload["text"])

    def _target(self):
        """无参数；读取提醒配置中的 QQ 目标与唤醒策略，不访问其他服务数据库。"""
        path = Path(os.environ.get("SYNLOVE_REMINDERS_CONFIG")
                    or self.root / "reminders" / "config" / "reminderConfig.json")
        if not path.is_file():
            path = self.root / "newsDigest" / "config" / "newsDigest.json"
        if not path.is_file():
            return "", True
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        push = data.get("push") or {}
        if push.get("channel", "qq") != "qq":
            return "", bool(push.get("allowWakeupFallback", True))
        return str(push.get("userOpenid") or "").strip(), bool(push.get("allowWakeupFallback", True))
