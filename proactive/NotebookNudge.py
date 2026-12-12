"""功能：在适当时段轻提近期尚未提及的记事簿内容。
实现：水位与已提及标记只经记忆插件更新；文本经 Models 生成并由 Channels 投递。
注册参数：root 为提示词所在项目根；gateway 为跨服务出口；间隔默认 48 至 72 小时。
"""
import random
from datetime import datetime
from pathlib import Path


class NotebookNudge:
    """记事簿主动提醒的唯一执行器。"""

    def __init__(self, root, gateway, min_gap_ms=172800000, max_gap_ms=259200000):
        """root/gateway 为项目根和服务客户端；min_gap_ms/max_gap_ms 为提醒间隔。"""
        self.gateway = gateway
        self.min_gap = int(min_gap_ms)
        self.max_gap = max(self.min_gap, int(max_gap_ms))
        self.guidance = (Path(root) / "prompts" / "NotebookNudge.md").read_text(encoding="utf-8")

    def flush(self, now, last_user_at, rhythm, force=False):
        """now/last_user_at 为毫秒时间，rhythm 为画像作息，force 为强制播报。"""
        pending = self.gateway.notebook("notebook_unread", {"days": 7, "now": now}).get("entries", [])
        if not force and not rhythm.configured():
            return {"status": "no_rhythm"}
        if not pending:
            return {"status": "empty"}
        moment = datetime.fromtimestamp(now / 1000).astimezone()
        if not force and rhythm.sleeping(moment):
            return {"status": "sleep"}
        active = last_user_at is not None and now - last_user_at <= 600000
        if not force and not active and not rhythm.good_moment(moment):
            return {"status": "not_good_moment"}
        state = self.gateway.notebook("notebook_state")
        if "next_nudge_at" not in state:
            self._schedule(now)
            return {"status": "scheduled"}
        if not force and now < state["next_nudge_at"]:
            return {"status": "not_due"}
        picks = pending[:3]
        lines = []
        for row in picks:
            hours = max(0, round((now - row["created_at"]) / 3600000))
            age = "刚刚" if hours < 1 else f"{hours} 小时前" if hours < 24 else f"{round(hours / 24)} 天前"
            lines.append(f"- {row['title']}（{age}）")
        try:
            text = self.gateway.complete(self.guidance, "【最近记下的】\n" + "\n".join(lines))
        except Exception:
            return {"status": "model_failed"}
        if text == "无":
            self._schedule(now)
            return {"status": "skipped"}
        key = "notebook-nudge:" + str(state["next_nudge_at"]) + ":" + ",".join(row["id"] for row in picks)
        if not self.gateway.notify(text, key):
            return {"status": "delivery_failed"}
        self.gateway.notebook("notebook_mark_mentioned", {"ids": [row["id"] for row in picks], "now": now})
        self._schedule(now)
        return {"status": "sent", "count": len(picks)}

    def _schedule(self, now):
        """now 为毫秒时间；经记忆插件保存下一次提醒时间。"""
        next_at = now + self.min_gap + int(random.random() * max(1, self.max_gap - self.min_gap))
        self.gateway.notebook("notebook_set_state",
                              {"patch": {"next_nudge_at": next_at, "last_nudge_at": now}})
