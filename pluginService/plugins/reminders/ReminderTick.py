"""功能：提醒插件的到期调度与统一通知投递。

实现：只通过提醒插件的 fire_due 扫描所属仓储，投递统一交给 Channels 持久入队接口；
旧入口可注入 sender 做兼容测试，不直接访问 SQL 或具体 QQ 协议。
注册参数：root 为项目根；plugin 为唯一插件实例，app 为注入的测试应用；relay、sender 可注入。
"""

from pathlib import Path
import json
import os

from kernel.transport.NotificationPublisher import NotificationPublisher
from pluginService.plugins.reminders.LegacyReminderSettings import LegacyReminderSettings


class ReminderTick:
    """提醒到期执行的服务适配器；业务规则归 reminders 插件，出站归 Channels。"""

    def __init__(self, root=None, app=None, relay=None, sender=None, config_path=None, plugin=None):
        """root 为数据根；plugin 为所属插件、app 为可注入应用；relay/sender 为通知出口。"""
        self.root = Path(root) if root else Path(__file__).resolve().parents[3]
        self.app = app
        self.plugin = plugin
        self.relay = relay
        self.sender = sender
        self.config_path = config_path

    def fire_due(self):
        """无参数；扫描并投递到期提醒，成功后由插件推进记录，返回成功数量。"""
        path = Path(self.config_path or os.environ.get('SYNLOVE_REMINDERS_CONFIG') or
                    self.root / 'reminders/config/reminderConfig.json')
        if not path.is_absolute():
            path = self.root / path
        LegacyReminderSettings(self.root).ensure_config(path)
        config = json.loads(path.read_text(encoding='utf-8-sig'))
        push = config.get('push') or {}
        if not isinstance(push, dict) or not isinstance(push.get('enabled', True), bool):
            raise ValueError('提醒push.enabled必须为布尔值')
        if not push.get('enabled', True):
            return 0
        plugin = self.plugin or (self.app.plugin("reminders") if self.app is not None else None)
        if plugin is None:
            raise RuntimeError("提醒到期扫描缺少所属插件实例")
        return plugin.fire_due(self._deliver)

    def _deliver(self, text, key, expires):
        """text 为正文；key 含提醒ID与到期时间；expires供兼容发送器使用，持久通知不丢弃。"""
        if self.sender is not None:
            try:
                value = self.sender(text, key, expires)
            except TypeError:
                value = self.sender(text)
            return value if isinstance(value, dict) else {"ok": bool(value), "state": "queued"}
        if self.relay is not None:
            return self.relay.enqueue(text, key)
        return NotificationPublisher(self.root).push(text, event_key=key)
