"""功能：迁移期提醒入口兼容适配。

实现：将旧 CLI/服务调用转交给 reminders 插件的 ReminderTick；不保存提醒规则、不读数据库、
不直接发送 QQ。注册参数：root、app、relay、sender 与 ReminderTick 相同。
"""

from pluginService.plugins.reminders.ReminderTick import ReminderTick


class ReminderService:
    """旧提醒入口的薄兼容层；真实调度和出站分别归插件与 Channels。"""

    def __init__(self, root=None, app=None, sender=None, relay=None):
        """root 为项目根；app、sender、relay 为测试或服务装配注入项。"""
        self.tick = ReminderTick(root=root, app=app, relay=relay, sender=sender)
        self.sender = sender

    def fire_due(self):
        """无参数；调用统一 ReminderTick 执行到期提醒。"""
        self.tick.sender = self.sender
        return self.tick.fire_due()
