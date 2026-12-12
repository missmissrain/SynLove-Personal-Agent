"""功能：从主人画像备注推断可主动播报的时段。
实现：仅在睡眠、工作和午休三段作息全部显式出现时启用；没有默认时间表。
注册参数：notes 为图谱中的主人备注，默认空文本即未配置。
"""
import re
from datetime import datetime


class ProfileRhythm:
    """主动服务的画像作息判断；无持久状态副本。"""

    def __init__(self, notes=""):
        """notes 为主人备注；解析其中的完整作息区间。"""
        self.schedule = {}
        for name, pattern in (
                ("sleep", r"(?:睡眠|睡觉)[^0-9]{0,8}(\d{1,2}:\d{2})\s*[-~到至]\s*(\d{1,2}:\d{2})"),
                ("work", r"(?:上班|工作)[^0-9]{0,8}(\d{1,2}:\d{2})\s*[-~到至]\s*(\d{1,2}:\d{2})"),
                ("lunch", r"午休[^0-9]{0,8}(\d{1,2}:\d{2})\s*[-~到至]\s*(\d{1,2}:\d{2})")):
            found = re.search(pattern, str(notes))
            if found:
                start, end = self._minutes(found.group(1)), self._minutes(found.group(2))
                if start is not None and end is not None:
                    self.schedule[name] = (start, end)

    @staticmethod
    def _minutes(value):
        """value 为 HH:MM 文本；合法时返回当天分钟数，否则返回 None。"""
        found = re.fullmatch(r"(\d{1,2}):(\d{2})", value)
        if not found:
            return None
        hour, minute = int(found.group(1)), int(found.group(2))
        return hour * 60 + minute if hour < 24 and minute < 60 else None

    def configured(self):
        """无参数；仅三段完整作息齐全时返回真。"""
        return len(self.schedule) == 3

    def moment(self, now):
        """now 为本地 datetime；返回 sleep/work/lunch/free/unknown 时段。"""
        if not self.configured():
            return "unknown"
        current = now.hour * 60 + now.minute
        for name in ("sleep", "lunch", "work"):
            start, end = self.schedule[name]
            inside = (start <= current < end if start <= end
                      else current >= start or current < end)
            if inside:
                return name
        return "free"

    def good_moment(self, now=None):
        """now 为可选本地 datetime；判断是否处于午休或自由时间。"""
        return self.moment(now or datetime.now().astimezone()) in ("lunch", "free")

    def sleeping(self, now=None):
        """now 为可选本地 datetime；判断画像是否显示正在睡觉。"""
        return self.moment(now or datetime.now().astimezone()) == "sleep"
