"""事实服务的脱敏观测仓储。path 默认取 SYNLOVE_OBSERVATION_DB 或 runtime/observation.db。"""

import hashlib
import json
import os
from pathlib import Path

from kernel.storage.Repository import Repository
from kernel.storage.SqlDatabase import SqlDatabase


class ObservationRepository(Repository):
    """幂等追加、近期列表和计数均通过公共存储层。"""

    def __init__(self, path=None):
        """path 为观测数据库路径，沿用已有库及表。"""
        root = Path(__file__).resolve().parents[2]
        super().__init__(SqlDatabase(path or os.environ.get("SYNLOVE_OBSERVATION_DB")
                                    or root / "runtime/observation.db", timeout=5))
        self.execute("CREATE TABLE IF NOT EXISTS observation "
                     "(event_id TEXT PRIMARY KEY, at TEXT NOT NULL, record_json TEXT NOT NULL)")

    def append(self, args):
        """args.record 为已脱敏记录，返回事件 ID 及是否新写入。"""
        record = args.get("record")
        if not isinstance(record, dict):
            raise ValueError("record 必须是对象")
        encoded = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 16_384:
            raise ValueError("观测记录过大")
        stable = json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8")
        event_id = str(record.get("eventId") or hashlib.sha256(stable).hexdigest())
        inserted = self.execute("INSERT OR IGNORE INTO observation(event_id,at,record_json) VALUES(?,?,?)",
                                (event_id, str(record.get("at") or ""), encoded))
        return {"eventId": event_id, "inserted": inserted == 1}

    def recent(self, args):
        """args.limit 限制返回条数，最近写入的事件排在前面。"""
        limit = max(1, min(500, int(args.get("limit", 50))))
        rows = self.query("SELECT record_json FROM observation ORDER BY rowid DESC LIMIT ?", (limit,))
        return {"records": [json.loads(row["record_json"]) for row in rows]}

    def snapshot(self, args):
        """args 无必填项；返回事件数量和最新时间。"""
        return self.query("SELECT COUNT(*) AS count, MAX(at) AS latest FROM observation")[0]
