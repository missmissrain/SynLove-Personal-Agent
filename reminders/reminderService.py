"""功能：迁移期提醒到期投递桥和旧 CLI 启动路径；CRUD 与 SQL 已迁出。
实现：通过插件应用查询/完成提醒，暂保留原 QQ 投递，待 P03b 迁入调度与通道服务。
注册参数：root 默认项目根，app/sender 可注入；配置兼容原提醒配置与旧新闻配置。
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pluginService.service.PluginServiceApp import PluginServiceApp
from channels.QqDeliveryClient import QqDeliveryClient
from pluginService.plugins.reminders.ReminderScheduler import ReminderScheduler


class ReminderService:
    """仅保留待迁移的触发投递，不再复制提醒增删查规则和数据库操作。"""

    def __init__(self, root=None, app=None, sender=None):
        """root 为代码根；app 为插件应用；sender 可注入假投递函数，避免真实通知。"""
        self.root = Path(root) if root else Path(__file__).resolve().parents[1]
        self.app = app or PluginServiceApp(self.root / "pluginService")
        self.sender = sender

    def fire_due(self):
        """无参数；成功投递后推进记录，失败保留 pending；旧调度语义暂时保持。"""
        sender = self.sender or self._sender()
        if not hasattr(self.app, "_plugin"):
            return self._fire_compat(sender)
        plugin = self.app._plugin(self.app.loader.get("reminders"))
        adapter = (lambda text, key, expires: sender(text)) if sender else None
        return plugin.fire_due(adapter)

    def _fire_compat(self, sender):
        """sender 为兼容测试桥的投递器；通过旧应用动作完成一次迁移期回执。"""
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        rows = self.app.invoke("reminders", "pending", {"now": now})
        sent = 0
        for key, text, _, daily in rows:
            result = sender(text) if sender else {"ok": False}
            if not isinstance(result, dict) or result.get("ok") is not True:
                continue
            next_at = (time.strftime("%Y-%m-%d", time.localtime(time.time() + 86400))
                       + " " + daily + ":00") if daily else None
            self.app.invoke("reminders", "complete", {"id": key, "now": now, "nextAt": next_at})
            sent += 1
        return sent

    def _sender(self):
        """无参数；保留历史收件人配置，经 Channels 统一出站。"""
        path = Path(os.environ.get("SYNLOVE_REMINDERS_CONFIG")
                    or self.root / "reminders" / "config" / "reminderConfig.json")
        if not path.is_file():
            path = self.root / "newsDigest" / "config" / "newsDigest.json"
        config = json.loads(path.read_text(encoding="utf-8-sig"))
        push = config.get("push") or {}
        target = str(push.get("userOpenid") or "").strip()
        if target and push.get("channel", "qq") == "qq":
            return QqDeliveryClient(target, push.get("allowWakeupFallback", True)).push
        return None


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    from microServices.ServiceCli import ServiceCli
    sys.exit(ServiceCli("reminders", root).run(sys.argv[1:]))
