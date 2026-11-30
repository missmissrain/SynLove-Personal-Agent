"""功能：管理记忆服务的所属文件。注册参数：directory 为配置的存储目录。"""

import json
import re
import threading
import time
from pathlib import Path
from pluginService.plugins.memory.JsonLines import JsonLines

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_TEXT = 200_000
MAX_LIMIT = 100


class TimelineRepository:
    """维护所属记忆数据及原有磁盘格式。"""

    def __init__(self, directory):
        """directory 为记忆服务配置的存储目录。"""
        self.directory = Path(directory).resolve()
        self.lock = threading.RLock()

    def _date(self, value):
        """value 为日期字符串；校验后返回规范日期，否则抛出协议错误。"""
        text = str(value or "").strip()
        if not DATE_RE.fullmatch(text):
            raise ValueError("date 必须是 YYYY-MM-DD")
        return text

    def _entry(self, value):
        """value 为待写入记录；校验稳定 id、角色和正文，返回可持久化副本。"""
        if not isinstance(value, dict):
            raise ValueError("entry 必须是对象")
        item = dict(value)
        if not isinstance(item.get("id"), str) or not item["id"].strip():
            raise ValueError("entry.id 不能为空")
        if item.get("role") not in ("user", "assistant"):
            raise ValueError("entry.role 必须是 user 或 assistant")
        if not isinstance(item.get("text"), str) or len(item["text"]) > MAX_TEXT:
            raise ValueError("entry.text 无效或过长")
        if not isinstance(item.get("ts"), (int, float)):
            item["ts"] = int(time.time() * 1000)
        return item

    def append_entry(self, entry):
        """entry 为一条已校验记录；按日期幂等追加并返回是否实际写入。"""
        item = self._entry(entry)
        date = self._date(item.get("date") or time.strftime("%Y-%m-%d", time.localtime(item["ts"] / 1000)))
        item["date"] = date
        target = self.directory / "days" / f"{date}.jsonl"
        with self.lock:
            target.parent.mkdir(parents=True, exist_ok=True)
            current = JsonLines.read(target)
            if any(row.get("id") == item["id"] for row in current):
                return False
            with target.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n")
            return True

    def read_day(self, date, include_entries=True):
        """date 为日期；读取摘要和当天记录，不允许通过路径穿越。"""
        day = self._date(date)
        path = self.directory / "days" / f"{day}.jsonl"
        entries = JsonLines.read(path) if include_entries else []
        summary_path = self.directory / "days" / f"{day}.summary.md"
        try:
            summary = summary_path.read_text(encoding="utf-8") if summary_path.exists() else ""
        except OSError:
            summary = ""
        return {"date": day, "summary": summary, "entries": entries}

    def days(self, limit=14):
        """limit 为最大日期数量；返回按日期倒序的轻量索引。"""
        amount = max(1, min(int(limit or 14), MAX_LIMIT))
        result = []
        folder = self.directory / "days"
        if not folder.exists():
            return result
        for path in sorted(folder.glob("*.jsonl"), reverse=True)[:amount]:
            if DATE_RE.fullmatch(path.stem):
                rows = JsonLines.read(path)
                result.append({"date": path.stem, "entries": len(rows),
                               "lastTs": max((row.get("ts", 0) for row in rows), default=0)})
        return result

    def search(self, keyword, limit=20):
        """keyword 为非空关键词；返回最新命中的日期、角色和短正文。"""
        text = str(keyword or "").strip().lower()
        if not text:
            raise ValueError("keyword 不能为空")
        amount = max(1, min(int(limit or 20), MAX_LIMIT))
        hits = []
        for day in self.days(MAX_LIMIT):
            for row in self.read_day(day["date"])["entries"]:
                if text in str(row.get("text", "")).lower():
                    hits.append({"date": day["date"], "entry": row})
        return list(reversed(hits[-amount:]))

    def _rewrite_day(self, date, rows):
        """date 为合法日期，rows 为该日完整记录；原子替换权威 JSONL 文件。"""
        JsonLines.write(self.directory / "days" / f"{self._date(date)}.jsonl", rows)

    def update_entry(self, date, entry_id, patch):
        """按日期和稳定 ID更新标量字段，拒绝修改 id、日期、角色和时间。"""
        day = self._date(date)
        if not isinstance(entry_id, str) or not entry_id.strip() or not isinstance(patch, dict):
            raise ValueError("entryId 或 patch 无效")
        forbidden = {"id", "date", "role", "ts"}
        if forbidden.intersection(patch):
            raise ValueError("不能修改记录的身份字段")
        with self.lock:
            rows = JsonLines.read(self.directory / "days" / f"{day}.jsonl")
            for index, row in enumerate(rows):
                if row.get("id") == entry_id:
                    rows[index] = {**row, **patch}
                    self._rewrite_day(day, rows)
                    return True
        return False

    def update_attachment(self, date, entry_id, attachment_id, description):
        """更新指定附件描述；找不到记录或附件时返回 false，不创建幽灵记录。"""
        if not isinstance(description, str) or len(description) > MAX_TEXT:
            raise ValueError("description 无效或过长")
        day = self._date(date)
        with self.lock:
            rows = JsonLines.read(self.directory / "days" / f"{day}.jsonl")
            for row in rows:
                if row.get("id") != entry_id:
                    continue
                attachments = row.get("attachments")
                if not isinstance(attachments, list):
                    return False
                for attachment in attachments:
                    if isinstance(attachment, dict) and attachment.get("id") == attachment_id:
                        attachment["description"] = description
                        self._rewrite_day(day, rows)
                        return True
                return False
        return False

    def update_summary(self, date, summary, meta=None):
        """原子写入指定日期摘要及摘要元数据；摘要不写入对话 JSONL。"""
        day = self._date(date)
        if not isinstance(summary, str) or len(summary) > MAX_TEXT:
            raise ValueError("summary 无效或过长")
        folder = self.directory / "days"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{day}.summary.md"
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(summary, encoding="utf-8")
        temporary.replace(target)
        if isinstance(meta, dict):
            meta_path = folder / f"{day}.summary.json"
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        return True
