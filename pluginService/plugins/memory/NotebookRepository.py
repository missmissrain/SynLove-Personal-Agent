"""功能：记忆插件持有的主动研究记事簿与提醒水位。
实现：沿用既有 entries.jsonl/state.json，服务内加锁并原子替换，供公共 MCP 唯一读写。
注册参数：directory 为既有记事簿目录；limit 默认 8，days 默认 14。
"""

import json
import random
import threading
import time
import uuid
from pathlib import Path

from pluginService.plugins.memory.JsonLines import JsonLines


class NotebookRepository:
    """记事簿的唯一写入方；保留历史文件格式及现有条目 ID。"""

    def __init__(self, directory):
        """directory 为服务所属记事簿目录；不在其他服务创建文件。"""
        self.directory = Path(directory).resolve()
        self.lock = threading.RLock()
        self.entries_path = self.directory / "entries.jsonl"
        self.state_path = self.directory / "state.json"

    def entries(self):
        """无参数；返回格式有效的全部既有条目。"""
        with self.lock:
            return [row for row in JsonLines.read(self.entries_path)
                    if isinstance(row.get("id"), str) and isinstance(row.get("summary"), str)
                    and isinstance(row.get("created_at"), (int, float))
                    and isinstance(row.get("fresh_hours"), (int, float))]

    def append(self, args):
        """args 为主题、标题、摘要、来源、保鲜小时与可选时间戳；追加并返回新条目。"""
        title = args.get("title")
        summary = args.get("summary")
        if not isinstance(title, str) or not isinstance(summary, str):
            raise ValueError("记事簿标题和摘要必须为文本")
        sources = args.get("sources", [])
        if not isinstance(sources, list) or any(not isinstance(item, str) for item in sources):
            raise ValueError("记事簿来源无效")
        now = int(args.get("created_at") or time.time() * 1000)
        fresh = float(args.get("fresh_hours", 96))
        if not 1 <= fresh <= 8760:
            raise ValueError("记事簿保鲜时间无效")
        ident = args.get("id") or "note-" + str(now) + "-" + uuid.uuid4().hex[:6]
        if not isinstance(ident, str) or not 1 <= len(ident) <= 200:
            raise ValueError("记事簿条目编号无效")
        row = {"id": ident,
               "topic_id": str(args.get("topic_id") or "")[:200],
               "kind": str(args.get("kind") or "")[:80], "title": title[:300],
               "summary": summary[:2000], "sources": sources[:3],
               "created_at": now, "fresh_hours": fresh}
        with self.lock:
            rows = self.entries()
            old = next((item for item in rows if item["id"] == ident), None)
            if old is not None:
                return old
            rows.append(row)
            JsonLines.write(self.entries_path, rows[-400:] if len(rows) > 500 else rows)
            if self.state().get("next_nudge_at") is None:
                self.set_state({"next_nudge_at": now + random.randrange(48, 72) * 3600000})
        return row

    def get(self, ident):
        """ident 为条目 ID；返回匹配条目或 None。"""
        return next((row for row in self.entries() if row["id"] == ident), None)

    def recent(self, days, now, limit=8):
        """days/now/limit 为天数、毫秒时间与数量；返回新到旧的近期条目。"""
        since = now - max(1, days) * 86400000
        return sorted((row for row in self.entries() if row.get("created_at", 0) >= since),
                      key=lambda row: row["created_at"], reverse=True)[:limit]

    def search(self, query, now, limit=8):
        """query/now/limit 为关键词、当前时间和数量；匹配标题、摘要及类型。"""
        word = str(query).strip().lower()
        if not word:
            return []
        return sorted((row for row in self.entries() if word in
                       "\n".join(str(row.get(key, "")) for key in ("title", "summary", "kind")).lower()),
                      key=lambda row: row["created_at"], reverse=True)[:limit]

    def unread(self, days, now):
        """days/now 为查询时间窗；返回仍未在聊天中提到的条目。"""
        since = now - max(1, days) * 86400000
        return sorted((row for row in self.entries() if row.get("mentioned_at") is None
                       and row.get("created_at", 0) >= since), key=lambda row: row["created_at"])

    def mark_mentioned(self, ids, at):
        """ids 为已播条目 ID 集合、at 为毫秒时间；原子标记已提及。"""
        if not isinstance(ids, list) or any(not isinstance(item, str) for item in ids):
            raise ValueError("记事簿条目编号无效")
        with self.lock:
            rows = self.entries()
            for row in rows:
                if row["id"] in ids:
                    row["mentioned_at"] = at
            JsonLines.write(self.entries_path, rows)
        return {"updated": sum(row["id"] in ids for row in rows)}

    def state(self):
        """无参数；读取提醒水位，损坏状态按初始版本处理。"""
        with self.lock:
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("状态不是对象")
            except (OSError, ValueError):
                raw = {}
            return {"version": 1, **{key: raw[key] for key in ("next_nudge_at", "last_nudge_at")
                                      if isinstance(raw.get(key), (int, float))}}

    def set_state(self, patch):
        """patch 为提醒水位字段；拒绝其他状态并原子写入。"""
        if not isinstance(patch, dict) or any(key not in ("next_nudge_at", "last_nudge_at")
                                               for key in patch):
            raise ValueError("记事簿状态字段无效")
        with self.lock:
            state = {**self.state(), **patch, "version": 1}
            self.directory.mkdir(parents=True, exist_ok=True)
            temp = self.state_path.with_suffix(".json.tmp")
            temp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.state_path)
        return state

    def handle(self, action, args):
        """action/args 为公共 MCP 动作及参数；只暴露记事簿固定操作集合。"""
        now = int(args.get("now") or time.time() * 1000)
        limit = min(20, max(1, int(args.get("limit", 8))))
        if action == "notebook_entries":
            return {"entries": self.entries()}
        if action == "notebook_append":
            return {"entry": self.append(args)}
        if action == "notebook_get":
            return {"entry": self.get(str(args.get("id") or ""))}
        if action == "notebook_recent":
            return {"entries": self.recent(int(args.get("days", 14)), now, limit)}
        if action == "notebook_search":
            return {"entries": self.search(args.get("query", ""), now, limit)}
        if action == "notebook_unread":
            return {"entries": self.unread(int(args.get("days", 7)), now)}
        if action == "notebook_mark_mentioned":
            return self.mark_mentioned(args.get("ids"), now)
        if action == "notebook_state":
            return self.state()
        if action == "notebook_set_state":
            return self.set_state(args.get("patch"))
        raise ValueError("未知记事簿动作：" + str(action))
