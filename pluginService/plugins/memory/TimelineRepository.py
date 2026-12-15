"""功能：管理记忆服务的所属文件。注册参数：directory 为配置的存储目录。"""

import json
import os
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
        if os.environ.get('DSH_TIMELINE_PERSIST_REASONING') != '1':
            item.pop('reasoning', None)
        if not isinstance(item.get("id"), str) or not item["id"].strip():
            raise ValueError("entry.id 不能为空")
        if item.get("role") not in ("user", "assistant", "rehearsal"):
            raise ValueError("entry.role 必须是 user、assistant 或 rehearsal")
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
                if item["role"] == "rehearsal":
                    self._rehearsal_index(date, current)
                return False
            body = (json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            with target.open("a+b") as handle:
                if handle.seek(0, os.SEEK_END):
                    handle.seek(-1, os.SEEK_END)
                    if handle.read(1) != b"\n":
                        # 保留损坏行原字节，为下一条有效记录补齐边界。
                        body = b"\n" + body
                handle.write(body)
            self.summary_state(date, False)
            if item["role"] == "rehearsal":
                self._rehearsal_index(date, current + [item])
            return True

    def _rehearsal_index(self, date, rows):
        """date 为所属日期，rows 为权威日记录；重算预演索引，使部分失败重试不重复计数。"""
        path = self.directory / "index.json"
        data = (json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file()
                else {"version": 1, "timezone": "Asia/Shanghai"})
        days = data.setdefault("days", {})
        meta = days.setdefault(date, {"date": date, "timezone": "Asia/Shanghai"})
        stamps = [int(row.get("ts") or 0) for row in rows]
        meta.update(entries=len(rows), first_ts=min(stamps), last_ts=max(stamps),
                    updated_at=int(time.time() * 1000))
        for role in ("user", "assistant", "rehearsal"):
            meta[role + "_entries"] = sum(row.get("role") == role for row in rows)
        data["updated_at"] = meta["updated_at"]
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)

    def read_day(self, date, include_entries=True):
        """date 为日期；读取摘要和当天记录，不允许通过路径穿越。"""
        day = self._date(date)
        path = self.directory / "days" / f"{day}.jsonl"
        entries = JsonLines.read(path)
        summary_path = self.directory / "days" / f"{day}.summary.md"
        try:
            summary = summary_path.read_text(encoding="utf-8") if summary_path.exists() else ""
        except OSError:
            summary = ""
        return {"date": day, "summary": summary, "entries": entries if include_entries else [],
                "meta": self._metadata(day, entries)}

    def days(self, limit=14, offset=0):
        """limit 为页大小，offset 为日期偏移；返回按日期倒序的元数据索引。"""
        if offset < 0:
            raise ValueError("offset 不能为负")
        amount = max(1, min(int(limit or 14), MAX_LIMIT))
        result = []
        folder = self.directory / "days"
        if not folder.exists():
            return result
        paths = [path for path in sorted(folder.glob("*.jsonl"), reverse=True) if DATE_RE.fullmatch(path.stem)]
        for path in paths[offset:offset + amount]:
            meta = self._metadata(path.stem, JsonLines.read(path))
            result.append({**meta, "lastTs": meta.get("last_ts", 0)})
        return result

    def _metadata(self, date, rows):
        """date 为合法日期，rows 为当日权威条目；提供跨语言统一计数与时间字段，不写索引。"""
        path = self.directory / "days" / f"{date}.jsonl"
        stamps = [int(row.get("ts") or 0) for row in rows]
        meta = {"date": date, "timezone": "Asia/Shanghai", "entries": len(rows),
                "user_entries": sum(row.get("role") == "user" for row in rows),
                "assistant_entries": sum(row.get("role") == "assistant" for row in rows),
                "updated_at": int(path.stat().st_mtime * 1000) if path.exists() else 0}
        if stamps:
            meta.update(first_ts=min(stamps), last_ts=max(stamps))
        summary = path.with_suffix(".summary.md")
        if summary.is_file():
            meta['summary_updated_at'] = (int(summary.stat().st_mtime * 1000)
                                          if not path.is_file() or summary.stat().st_mtime_ns >= path.stat().st_mtime_ns else 0)
        return meta

    def search(self, keyword, limit=20, start=None, end=None, user=None, session=None):
        """keyword/limit为检索词和上限；start/end为日期范围，user/session为可选来源过滤，扫描全部日期。"""
        text = str(keyword or "").strip().lower()
        if not text:
            raise ValueError("keyword 不能为空")
        amount = max(1, min(int(limit or 20), MAX_LIMIT))
        hits = []
        start, end = self._date(start) if start is not None else None, self._date(end) if end is not None else None
        for path in sorted((self.directory / 'days').glob('*.jsonl'), reverse=True):
            if not DATE_RE.fullmatch(path.stem) or start and path.stem < start or end and path.stem > end:
                continue
            for row in JsonLines.read(path):
                if (text in str(row.get('text', '')).lower() and (user is None or row.get('user_id') == user)
                        and (session is None or row.get('session_id') == session)):
                    hits.append({'date': path.stem, 'entry': row})
                    if len(hits) == amount:
                        return hits
        return hits

    def read_window(self, since, until=None, offset=0, limit=100):
        """since/until 为毫秒闭开窗口，offset 为命中偏移；分页读取所有日期，不受日期索引上限限制。

        保持文件名和文件内顺序；分页期间修改历史记录需重新查询，不提供快照隔离。
        """
        if offset < 0 or not 1 <= limit <= 100 or until is not None and until < since:
            raise ValueError("时间窗或分页参数无效")
        rows, matched, size = [], 0, 0
        for path in sorted((self.directory / "days").glob("*.jsonl")):
            for row in JsonLines.read(path):
                ts = int(row.get("ts") or 0)
                if ts < since or until is not None and ts >= until:
                    continue
                if matched >= offset:
                    if len(rows) >= limit or rows and size >= 1024 * 1024:
                        return {"entries": rows, "nextOffset": matched}
                    rows.append(row)
                    size += len(json.dumps(row, ensure_ascii=False).encode("utf-8"))
                matched += 1
        return {"entries": rows, "nextOffset": None}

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
        self.summary_state(day, False)
        if isinstance(meta, dict):
            meta_path = folder / f"{day}.summary.json"
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        return True

    def summary_state(self, date=None, failed=None):
        """date为可选所属日期；failed=True累计失败、False清除，缺省只读；保留三次失败暂停策略。"""
        if failed is not None and type(failed) is not bool or date is None and failed is not None:
            raise ValueError('摘要失败状态参数无效')
        day = self._date(date) if date is not None else None
        path = self.directory / 'summaryFailures.json'
        with self.lock:
            state = json.loads(path.read_text('utf-8')) if path.is_file() else {}
            if not isinstance(state, dict):
                raise ValueError('摘要失败状态损坏')
            if failed is not None:
                if failed:
                    state[day] = int(state.get(day, 0)) + 1
                elif day in state:
                    state.pop(day)
                else:
                    return state
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix('.tmp')
                temporary.write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
                temporary.replace(path)
            return state
