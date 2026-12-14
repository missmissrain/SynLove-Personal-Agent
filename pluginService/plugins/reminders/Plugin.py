"""功能：提醒插件的增删查规则与展示入口。
实现：校验时间规则后交 ReminderRepository；MCP 协议由公共层承载。
注册参数：root 默认项目根，repo/clock 可注入；库路径兼容 SYNLOVE_REMINDERS_DB。
"""

import os
import re
import time
from pathlib import Path
from threading import Lock
from pluginService.plugins.reminders.ReminderRepository import ReminderRepository
from pluginService.plugins.reminders.ReminderScheduler import ReminderScheduler


class Plugin:
    """提醒规则唯一实现；不在本类启动轮询或直接发送消息。"""

    def __init__(self, root=None, repo=None, clock=None, config=None):
        """root 为数据根；repo/clock 可注入；config 为目录登记的所属库路径。"""
        root = Path(root) if root else Path(__file__).resolve().parents[3]
        path = (config or {}).get("databasePath") or os.environ.get("SYNLOVE_REMINDERS_DB") \
            or root / "runtime" / "reminders.db"
        path = Path(path)
        self.repo = repo or ReminderRepository(path if path.is_absolute() else root / path)
        self.clock = clock or time.time
        self.config = config or {}
        self.root = root
        self._delivery_lock = Lock()

    def capabilities(self):
        """无参数；返回插件提供的能力名。"""
        return ["reminders"]

    def fire_due(self, sender=None):
        """sender 为投递适配器；扫描并推进到期提醒，返回成功数量。"""
        with self._delivery_lock:
            return ReminderScheduler(self.repo, sender, self.clock).fire_due()

    def handle(self, action, payload):
        """action 为应用动作；payload 为参数；内部迁移桥动作不注册为 MCP 工具。"""
        if action == "tick":
            from pluginService.plugins.reminders.ReminderTick import ReminderTick
            return {"fired": ReminderTick(self.root, plugin=self,
                                           config_path=self.config.get("businessConfigPath")).fire_due()}
        if action == "snapshot":
            return self.repo.snapshot()
        if action == "pending":
            return self.repo.pending(payload.get("now"))
        if action == "complete":
            return self.repo.complete(payload["id"], payload["now"], payload.get("nextAt"))
        if action == "add":
            key, when = self.add(payload)
            text = f"已创建提醒 #{key}，下次触发：{when}"
        elif action == "list":
            text = "\n".join(f"#{row[0]} {row[2]} "
                             f"{'每天 ' + row[3] if row[3] else '一次性'} {row[1]}"
                             for row in self.repo.pending()) or "（没有待触发的提醒）"
        elif action in ("delete", "reschedule"):
            key = payload.get("id")
            if isinstance(key, bool) or not isinstance(key, int) or key < 1:
                raise ValueError("提醒ID必须为正整数")
            with self._delivery_lock:
                if action == "delete":
                    text = "已删除" if self.repo.remove(key) else "没找到该提醒"
                else:
                    when, daily = self._schedule(payload, self.clock())
                    if not self.repo.reschedule(key, when, daily):
                        raise ValueError("没找到待触发的提醒")
                    text = f"已调整提醒 #{key}，下次触发：{when}"
        else:
            raise ValueError("未知提醒动作：" + str(action))
        return {"content": [{"type": "text", "text": text}]}

    def add(self, payload):
        """payload 含 text 及三选一时间；严格校验后保存，返回主键和下次时间。"""
        text = payload.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise ValueError("提醒内容必须为1至4000个字符")
        now = self.clock()
        when, daily = self._schedule(payload, now)
        created = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
        return self.repo.add(text, when, daily, created), when

    def _schedule(self, payload, now):
        """payload 指定一种时间规则，now 为当前时间戳。返回下次触发时间与每日规则。"""
        at, daily, seconds = (payload.get(key) for key in ("at", "dailyAt", "inSeconds"))
        if sum(value is not None for value in (at, daily, seconds)) != 1:
            raise ValueError("at、dailyAt、inSeconds必须且只能选择一个")
        if seconds is not None:
            if isinstance(seconds, bool) or not isinstance(seconds, int) or not 1 <= seconds <= 31536000:
                raise ValueError("相对提醒时间必须为1至31536000秒的整数")
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now + seconds))
        elif at is not None:
            if not isinstance(at, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", at):
                raise ValueError("一次性时间必须为YYYY-MM-DD HH:MM")
            parsed = time.strptime(at, "%Y-%m-%d %H:%M")
            when = time.strftime("%Y-%m-%d %H:%M:%S", parsed)
            if when[:-3] != at or time.mktime(parsed) <= now:
                raise ValueError("提醒时间必须为有效的未来日期")
        else:
            if not isinstance(daily, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", daily):
                raise ValueError("每日时间必须为HH:MM")
            date = time.strftime("%Y-%m-%d", time.localtime(now))
            when = date + " " + daily + ":00"
            if time.mktime(time.strptime(when, "%Y-%m-%d %H:%M:%S")) <= now:
                when = time.strftime("%Y-%m-%d", time.localtime(now + 86400)) + " " + daily + ":00"
        return when, daily
