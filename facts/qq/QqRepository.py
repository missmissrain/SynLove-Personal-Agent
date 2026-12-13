"""功能：事实服务的 QQ 状态仓储，处理持久出站、回执和消费者租约。
实现：通过公共 SQLite 工厂保留现有表与事务，调用方不接触连接。
注册参数：path 默认为 SYNLOVE_QQ_STATE_DB 或 runtime/qq-state.db。
"""

import json
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from kernel.storage.SqlDatabase import SqlDatabase
from facts.qq.QqIngressRepository import QqIngressRepository


class QqRepository:
    """负责 QQ 状态数据，不连接消息平台。"""

    def __init__(self, path=None):
        """path 为现有状态库路径，缺省使用当前部署配置。"""
        root = Path(__file__).resolve().parents[2]
        self.database = SqlDatabase(
            path or os.environ.get("SYNLOVE_QQ_STATE_DB") or root / "runtime/qq-state.db",
            timeout=5, row_factory=SqlDatabase.NAMED_ROW)
        self.ingress = QqIngressRepository(self.database)

    @contextmanager
    def _session(self):
        """无参数；建立有界等待的写会话，异常回滚并关闭连接。"""
        with self.database.session() as db:
            db.execute("PRAGMA busy_timeout=5000")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS qq_outbox (
                  id TEXT PRIMARY KEY,
                  target_json TEXT NOT NULL,
                  text TEXT NOT NULL,
                  msg_id TEXT,
                  attempt INTEGER NOT NULL DEFAULT 0,
                  next_at INTEGER NOT NULL DEFAULT 0,
                  status TEXT NOT NULL CHECK(status IN ('pending','failed_terminal')),
                  sent_parts_json TEXT NOT NULL DEFAULT '[]',
                  error TEXT,
                  created_at INTEGER NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS qq_outbox_dedupe
                  ON qq_outbox(msg_id, target_json, text)
                  WHERE msg_id IS NOT NULL AND status <> 'failed_terminal';
                CREATE TABLE IF NOT EXISTS qq_lease (
                  id INTEGER PRIMARY KEY CHECK(id=1),
                  owner_id TEXT NOT NULL,
                  pid INTEGER NOT NULL,
                  started_at INTEGER NOT NULL,
                  heartbeat_at INTEGER NOT NULL,
                  account_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS qq_task_receipts (
                  key TEXT PRIMARY KEY, item_id TEXT UNIQUE NOT NULL
                );
                """
            )
            yield db

    def import_legacy_outbox(self, path, legacy_lease, alive):
        """将 path 的旧队列一次性导入。legacy_lease 与 alive 用于拒绝在线迁移。"""
        with self._session() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS qq_migrations(name TEXT PRIMARY KEY)")
            if db.execute("SELECT 1 FROM qq_migrations WHERE name='legacy-outbox-v1'").fetchone():
                return
            owner = legacy_lease()
            if owner and alive(owner["pid"]):
                raise RuntimeError("请先停止使用旧 JSON 出箱的 QQ 网关")
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                data = {"version": 1, "rows": []}
            if data.get("version") != 1 or not isinstance(data.get("rows"), list):
                raise ValueError("旧 QQ 出箱格式无效")
            receipts = dict(data.get("receipts", {}))
            created = min(int(time.time() * 1000), db.execute(
                "SELECT COALESCE(MIN(created_at), ?) FROM qq_outbox", (int(time.time() * 1000),)
            ).fetchone()[0]) - len(data["rows"])
            for offset, row in enumerate(data["rows"]):
                db.execute(
                    "INSERT INTO qq_outbox VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (row["id"], json.dumps(row["target"], sort_keys=True, ensure_ascii=False), row["text"],
                     row.get("msgId"), row["attempt"], row["next_at"], row["status"],
                     json.dumps(row["sent_parts"]), row.get("error"), created + offset),
                )
                key = row.get("dedupeKey")
                if key and receipts.setdefault(key, row["id"]) != row["id"]:
                    raise ValueError("旧 QQ 出箱的去重键重复")
            db.executemany("INSERT INTO qq_task_receipts VALUES(?,?)", receipts.items())
            db.execute("INSERT INTO qq_migrations VALUES('legacy-outbox-v1')")

    def _row(self, row):
        """row 为 SQLite 行；转换为稳定的 QQ 状态对象。"""
        if row is None:
            return None
        item = dict(row)
        item["target"] = json.loads(item.pop("target_json"))
        item["sent_parts"] = json.loads(item.pop("sent_parts_json") or "[]")
        return item

    def enqueue(self, args):
        """args 中 reply 为出站消息和幂等键；原子登记后返回队列项。"""
        with self._session() as db:
            reply = args.get("reply") or {}
            text = str(reply.get("text", "")).strip()
            target = reply.get("target")
            if not text or not isinstance(target, dict):
                raise ValueError("reply 必须包含非空 text 和 object target")
            target_json = json.dumps(target, ensure_ascii=False, sort_keys=True)
            msg_id = reply.get("msgId")
            task_key = reply.get("dedupeKey")
            if task_key or msg_id is not None:
                # 两类幂等键都在同一写事务内完成查询和登记。
                db.execute("BEGIN IMMEDIATE")
            if task_key:
                prior = db.execute("SELECT item_id FROM qq_task_receipts WHERE key=?",
                                   (str(task_key),)).fetchone()
                if prior:
                    return {"outbox": {"id": prior["item_id"]}}
            if msg_id is not None:
                old = db.execute(
                    "SELECT * FROM qq_outbox WHERE msg_id=? AND target_json=? AND text=? AND status <> 'failed_terminal'",
                    (str(msg_id), target_json, text),
                ).fetchone()
                if old:
                    return {"outbox": self._row(old)}
            item_id = str(uuid.uuid4())
            now = int(time.time() * 1000)
            db.execute(
                "INSERT INTO qq_outbox(id,target_json,text,msg_id,created_at,status) VALUES(?,?,?,?,?,'pending')",
                (item_id, target_json, text, None if msg_id is None else str(msg_id), now),
            )
            if task_key:
                db.execute("INSERT INTO qq_task_receipts VALUES(?,?)", (str(task_key), item_id))
            return {"outbox": self._row(db.execute("SELECT * FROM qq_outbox WHERE id=?", (item_id,)).fetchone())}

    def list_pending(self, args):
        """args 中 limit 为查询上限；返回待发送队列。"""
        with self._session() as db:
            limit = max(1, min(1024, int(args.get("limit", 1024))))
            rows = db.execute(
                "SELECT * FROM qq_outbox WHERE status <> 'failed_terminal' ORDER BY created_at LIMIT ?",
                (limit,),
            ).fetchall()
            return {"outbox": [self._row(row) for row in rows]}

    def get(self, args):
        """args 中 id 为消息 ID；在同一快照返回队列记录和投递状态。"""
        with self._session() as db:
            db.execute("BEGIN")
            key = (str(args["id"]),)
            row = db.execute("SELECT * FROM qq_outbox WHERE id=?", key).fetchone()
            if row is not None:
                return {"outbox": self._row(row),
                        "delivery": {"status": row["status"], **({"error": row["error"]} if row["error"] else {})}}
            receipt = db.execute("SELECT 1 FROM qq_task_receipts WHERE item_id=?", key).fetchone()
            return {"outbox": None, "delivery": {"status": "sent" if receipt else "missing"}}

    def mark_part_sent(self, args):
        """args 中 id 与 index 为消息和分段编号；记录已发送。"""
        with self._session() as db:
            item_id, index = str(args["id"]), int(args["index"])
            row = db.execute("SELECT sent_parts_json FROM qq_outbox WHERE id=?", (item_id,)).fetchone()
            if row is None:
                return {"updated": False}
            parts = json.loads(row["sent_parts_json"] or "[]")
            if index not in parts:
                parts.append(index)
            db.execute("UPDATE qq_outbox SET sent_parts_json=? WHERE id=?",
                       (json.dumps(sorted(set(parts))), item_id))
            return {"updated": True}

    def mark_sent(self, args):
        """args 中 id 为消息 ID；完成后移出队列。"""
        with self._session() as db:
            cursor = db.execute("DELETE FROM qq_outbox WHERE id=?", (str(args["id"]),))
            return {"updated": cursor.rowcount == 1}

    def mark_failed(self, args):
        """args 中 id、error 与 nextAt 为失败诊断和重试设置；terminal 指定终态。"""
        with self._session() as db:
            status = "failed_terminal" if bool(args.get("terminal")) else "pending"
            cursor = db.execute(
                "UPDATE qq_outbox SET attempt=attempt+1,error=?,next_at=?,status=? WHERE id=?",
                (str(args.get("error", ""))[:160], int(args.get("nextAt", 0)), status, str(args["id"])),
            )
            return {"updated": cursor.rowcount == 1}

    def get_lease(self, args):
        """args 中 无必填参数；返回当前消费者租约。"""
        with self._session() as db:
            return {"lease": dict(db.execute("SELECT * FROM qq_lease WHERE id=1").fetchone() or {}) or None}

    def acquire_lease(self, args):
        """args 中 ownerId、pid、startedAt、staleMs 与 accountId 描述候选消费者；尝试原子领取。"""
        with self._session() as db:
            now = int(time.time() * 1000)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM qq_lease WHERE id=1").fetchone()
            if row and now - int(row["heartbeat_at"]) <= max(1, int(args["staleMs"])):
                db.rollback()
                return {"acquired": False}
            db.execute(
                "INSERT INTO qq_lease(id,owner_id,pid,started_at,heartbeat_at,account_id) VALUES(1,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET owner_id=excluded.owner_id,pid=excluded.pid,"
                "started_at=excluded.started_at,heartbeat_at=excluded.heartbeat_at,account_id=excluded.account_id",
                (str(args["ownerId"]), int(args["pid"]), int(args["startedAt"]), now, str(args["accountId"])),
            )
            return {"acquired": True}

    def heartbeat_lease(self, args):
        """args 中 ownerId 为现有持有者；只续约本人。"""
        with self._session() as db:
            cursor = db.execute("UPDATE qq_lease SET heartbeat_at=? WHERE id=1 AND owner_id=?",
                                (int(time.time() * 1000), str(args["ownerId"])))
            return {"updated": cursor.rowcount == 1}

    def release_lease(self, args):
        """args 中 ownerId 为持有者；释放本人租约。"""
        with self._session() as db:
            cursor = db.execute("DELETE FROM qq_lease WHERE id=1 AND owner_id=?", (str(args["ownerId"]),))
            return {"updated": cursor.rowcount == 1}

    def snapshot(self, args):
        """args 中 无必填参数；汇总出站状态和租约。"""
        with self._session() as db:
            return {"outbox": self._queue_counts(db),
                    "lease": dict(db.execute("SELECT * FROM qq_lease WHERE id=1").fetchone() or {}) or None}

    @staticmethod
    def _queue_counts(db):
        """db 为状态库连接，返回出站状态计数。"""
        return {row["status"]: row["n"] for row in db.execute(
            "SELECT status, COUNT(*) AS n FROM qq_outbox GROUP BY status")}

    def channel_activity(self):
        """只读统计出站状态和最近活动，库缺失时返回空。"""
        if not self.database.path.is_file():
            return None
        database = SqlDatabase(self.database.path, read_only=True, row_factory=SqlDatabase.NAMED_ROW)
        with database.snapshot() as db:
            db.execute("BEGIN")
            counts = self._queue_counts(db)
            last = db.execute("SELECT MAX(created_at) FROM qq_outbox").fetchone()[0]
            lease = db.execute("SELECT pid,started_at FROM qq_lease WHERE id=1").fetchone()
            return counts, (last or 0) / 1000, lease
