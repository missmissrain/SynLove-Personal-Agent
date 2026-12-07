"""功能：提醒插件的到期扫描、投递和状态推进。
实现：使用所属 ReminderRepository 查询到期记录；sender 由 Channels 注入。
注册参数：repo 为提醒仓储；sender(text, key, expires) 中key含提醒ID与到期时间；clock 返回时间戳。
"""

import time


class ReminderScheduler:
    """提醒规则的唯一到期执行器，失败记录保持 pending。"""

    def __init__(self, repo, sender=None, clock=None):
        """repo 为所属仓储；sender 为投递适配器；clock 为可注入时间函数。"""
        self.repo = repo
        self.sender = sender
        self.clock = clock or time.time

    def fire_due(self):
        """无参数；扫描当前到期提醒，成功后完成一次性或推进每日提醒。"""
        now_ts = self.clock()
        now = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts))
        rows = self.repo.pending(now)
        sent = 0
        for key, text, due, daily in rows:
            expires = now_ts + 180
            try:
                result = self.sender(text, f"reminder:{key}:{due}", expires) if self.sender else {"ok": False, "detail": "未配置投递通道"}
                ok = isinstance(result, dict) and result.get("ok") is True
                detail = str(result.get("detail") or "")[:160] if isinstance(result, dict) else ""
            except Exception as error:
                ok, detail = False, f"{type(error).__name__}: {error}"[:160]
            if not ok:
                continue
            next_at = (time.strftime("%Y-%m-%d", time.localtime(now_ts + 86400))
                       + " " + daily + ":00") if daily else None
            self.repo.complete(key, now, next_at)
            sent += 1
        return sent
