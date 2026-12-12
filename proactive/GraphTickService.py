"""功能：按时间线增量和回溯请求驱动图谱计算。
实现：读取复合水位、筛选最近日期和空闲记录，更新成功后提交水位并确认同一回溯请求。
注册参数：root 为项目根；memory/updater 为可注入客户端；idle_hours 默认 3，max_days 默认 7。
"""
import os
import time
from datetime import datetime, timezone

from proactive.GraphMemoryClient import GraphMemoryClient
from proactive.GraphUpdater import GraphUpdater


class GraphTickService:
    """图谱单轮调度器，失败时保留复合水位供下轮重试。"""

    def __init__(self, root, memory=None, updater=None, idle_hours=None, max_days=7):
        """root 为项目根，memory/updater 为可注入接口，idle_hours/max_days 为增量筛选上限。"""
        self.memory = memory or GraphMemoryClient(root)
        self.updater = updater or GraphUpdater(root, memory=self.memory)
        hours = idle_hours if idle_hours is not None else os.environ.get("DSH_TIMELINE_IDLE_HOURS", "3")
        self.idle_ms = max(1.0, float(hours)) * 3600000
        self.max_days = max(1, int(max_days))

    def run_once(self, now=None):
        """now 为可注入毫秒时钟；消费增量或回溯请求，成功写回后推进复合水位。"""
        stamp = int(time.time() * 1000) if now is None else int(now)
        request = self.memory.backfill_status()
        backfill = request is not None
        days = int(request.get("days", self.max_days)) if backfill else self.max_days
        since, processed = self.memory.watermark()
        if backfill:
            since = 0
        selected = self.memory.list_days()[-days:]
        rows = []
        for day in selected:
            data = self.memory.read_day(day["date"])
            rows.extend(row for row in data.get("entries", [])
                        if row.get("role") != "rehearsal" and row.get("session_id") != "rehearsal")
        fresh = [row for row in rows if int(row["ts"]) > since
                 or (int(row["ts"]) == since and row["id"] not in processed)]
        fresh.sort(key=lambda row: int(row["ts"]))
        if not fresh:
            if backfill:
                self.memory.acknowledge_backfill(request["id"])
            return None
        last = max((int(row["ts"]) for row in rows), default=since)
        ids = [row["id"] for row in rows if int(row["ts"]) == last]
        if not backfill and stamp - last < self.idle_ms:
            return None
        records = [{"date": datetime.fromtimestamp(int(row["ts"]) / 1000, timezone.utc).date().isoformat(),
                    "role": row["role"], "text": row["text"]} for row in fresh]
        result = self.updater.update(records, full_scan=backfill and request.get("fullScan") is True)
        self.memory.set_watermark(last, ids)
        if backfill:
            self.memory.acknowledge_backfill(request["id"])
        return result
