"""功能：筛选到期时间线日期并提交摘要。
实现：经记忆 MCP 分页读取，按空闲和失败阈值筛选；逐日调用 Models，写回记忆插件。
注册参数：root 为项目根；memory 和 summarizer 为可注入客户端；idle_hours 默认 3。
"""
import os
import time
import uuid
import logging

from pluginService.client.MemoryClient import MemoryClient
from proactive.TimelineSummarizer import TimelineSummarizer


class TimelineSummaryService:
    """主动服务拥有的摘要执行器；记忆插件拥有全部持久状态。"""

    def __init__(self, root, memory=None, summarizer=None, idle_hours=None):
        """root 为项目根；memory/summarizer 为可注入接口；idle_hours 为最少空闲小时数。"""
        self.memory = memory or MemoryClient(root)
        self.summarizer = summarizer or TimelineSummarizer(root)
        hours = idle_hours if idle_hours is not None else os.environ.get("DSH_TIMELINE_IDLE_HOURS", "3")
        self.idle_ms = max(1.0, float(hours)) * 3600000

    def _admin(self, action, params=None):
        """action 为记忆管理动作；params 为可选参数；使用唯一操作号领取幂等回执。"""
        return self.memory.admin(uuid.uuid4().hex, action, params=params)

    def run_once(self, now=None):
        """now 为可注入毫秒时钟；扫描全部日期，逐日完成摘要，失败计数交记忆插件。"""
        stamp = int(time.time() * 1000) if now is None else int(now)
        failures = self._admin("summary-state").get("failures", {})
        offset, updated = 0, []
        while True:
            page = self.memory.call("memory_days", {"limit": 100, "offset": offset}).get("days")
            if not isinstance(page, list):
                raise RuntimeError("记忆日期分页协议无效")
            for day in page:
                date = day["date"]
                last = day.get("last_ts", day.get("lastTs"))
                if failures.get(date, 0) >= 3 or not isinstance(last, (int, float)):
                    continue
                if stamp - last < self.idle_ms or day.get("summary_updated_at", 0) >= last:
                    continue
                try:
                    row = self.memory.call("memory_read", {"date": date, "includeEntries": True})
                    text, model = self.summarizer.summarize(date, row["entries"])
                    result = self.memory.call("memory_update_summary", {
                        "date": date, "summary": text, "meta": {"model": model}})
                    if result.get("updated") is not True:
                        raise RuntimeError("记忆摘要写回失败")
                    updated.append(date)
                except Exception as error:
                    logging.getLogger("synlove.proactive.timeline").warning(
                        "时间线摘要失败：date=%s errorType=%s", date, type(error).__name__)
                    self._admin("summary-state", {"date": date, "failed": True})
            if len(page) < 100:
                return updated
            offset += len(page)
