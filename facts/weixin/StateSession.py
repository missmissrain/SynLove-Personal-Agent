"""功能：微信状态仓储的单连接会话，持有实际 SQL 与事务规则。
实现：读取、写入、去重及租约的 SQL 与旧接口保持一致。
注册参数：connection 为所属仓储创建的连接，无默认数据库路径。
"""

import hashlib
import json
import time
from shutil import copyfile


class StateSession:
    """封装事实服务的微信状态操作，调用方不接触表和 SQL。"""

    def __init__(self, connection):
        """connection 为当前请求的连接，由仓储负责关闭。"""
        self._db = connection

    def ensure_schema(self):
        """无参数；只创建状态服务需要的兼容表，不覆盖已有数据。"""
        self._db.executescript("""
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS transport_cursor (id INTEGER PRIMARY KEY CHECK(id=1), cursor TEXT NOT NULL, updated_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS route (user_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, updated_at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS delivery (
          delivery_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, session_id TEXT,
          status TEXT NOT NULL, received_at INTEGER NOT NULL, injected_at INTEGER,
          last_error TEXT, attempt INTEGER NOT NULL DEFAULT 0, context_token TEXT, payload_json TEXT
        );
        CREATE INDEX IF NOT EXISTS delivery_status_idx ON delivery(status, received_at);
        CREATE TABLE IF NOT EXISTS outbox (
          outbound_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, user_id TEXT NOT NULL,
          turn INTEGER, sequence INTEGER NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL,
          context_token TEXT, client_id TEXT NOT NULL, status TEXT NOT NULL,
          attempt INTEGER NOT NULL DEFAULT 0, next_retry_at INTEGER, last_error TEXT,
          created_at INTEGER NOT NULL, sent_at INTEGER, sent_parts_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE INDEX IF NOT EXISTS outbox_queue_idx ON outbox(status, session_id, sequence);
        CREATE TABLE IF NOT EXISTS turn_context (
          session_id TEXT NOT NULL, turn INTEGER NOT NULL, delivery_id TEXT NOT NULL,
          user_id TEXT NOT NULL, context_token TEXT, created_at INTEGER NOT NULL,
          PRIMARY KEY(session_id, turn)
        );
        CREATE TABLE IF NOT EXISTS consumer_lease (
          id INTEGER PRIMARY KEY CHECK(id=1), owner_id TEXT NOT NULL, pid INTEGER NOT NULL,
          process_started_at INTEGER NOT NULL, account_id TEXT NOT NULL,
          acquired_at INTEGER NOT NULL, heartbeat_at INTEGER NOT NULL
        );
        """)


    def row_json(self, row):
        """row 为 SQLite 行；返回 JSON 可序列化字典。"""
        if row is None:
            return None
        result = dict(row)
        if "payload_json" in result and isinstance(result["payload_json"], str):
            try:
                result["payload"] = json.loads(result["payload_json"])
            except json.JSONDecodeError:
                pass
        return result


    def get_cursor(self):
        """db 为状态连接；返回当前游标，初始为空字符串。"""
        row = self._db.execute("SELECT cursor FROM transport_cursor WHERE id=1").fetchone()
        return row["cursor"] if row else ""

    def import_legacy_routes(self, path):
        """path 为旧路由文件；导入游标、路由与已处理投递，失败回滚。"""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            if self.get_meta("legacy_routes_imported") or self.get_cursor() or self.list_users():
                self.set_meta("legacy_routes_imported", "1")
                self._db.execute("COMMIT")
                return False
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            sessions = data.get("sessions", {})
            deliveries = data.get("deliveries", [])
            cursor = data.get("cursor", "")
            if (not isinstance(sessions, dict) or not isinstance(deliveries, list)
                    or not isinstance(cursor, str)
                    or any(not isinstance(value, str) for value in [*sessions.values(), *deliveries])):
                raise ValueError("旧微信路由状态格式无效")
            now = int(time.time() * 1000)
            copyfile(path, path.with_name(f"{path.name}.migrated-{now}"))
            self._db.executemany("INSERT INTO route VALUES(?,?,?)",
                                 [(user, session, now) for user, session in sessions.items()])
            user = next(iter(sessions), "legacy")
            self._db.executemany(
                "INSERT OR IGNORE INTO delivery(delivery_id,user_id,session_id,status,received_at,injected_at) "
                "VALUES(?,?,?,'injected',?,?)", [(item, user, user, now, now) for item in deliveries])
            if cursor:
                self._db.execute("INSERT OR REPLACE INTO transport_cursor VALUES(1,?,?)", (cursor, now))
            self.set_meta("legacy_routes_imported", "1")
            self._db.execute("COMMIT")
            return True
        except Exception:
            self._db.execute("ROLLBACK")
            raise


    def set_cursor(self, cursor):
        """cursor 为平台游标；在事务中覆盖单例游标。"""
        now = int(time.time() * 1000)
        self._db.execute("BEGIN IMMEDIATE")
        try:
            self._db.execute("INSERT INTO transport_cursor(id,cursor,updated_at) VALUES(1,?,?) "
                       "ON CONFLICT(id) DO UPDATE SET cursor=excluded.cursor,updated_at=excluded.updated_at",
                       (str(cursor), now))
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise
        return True


    def get_session(self, user_id):
        """user_id 为微信用户标识；返回路由会话或空。"""
        row = self._db.execute("SELECT session_id FROM route WHERE user_id=?", (user_id,)).fetchone()
        return row["session_id"] if row else None


    def get_meta(self, key):
        """key 为状态元数据键；返回值或空。"""
        row = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None


    def set_meta(self, key, value):
        """key/value 为状态元数据；原子覆盖保存。"""
        self._db.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (key, value))
        return True


    def list_meta_prefix(self, prefix):
        """prefix 为元数据键前缀；返回排序后的键值对。"""
        rows = self._db.execute("SELECT key,value FROM meta WHERE key LIKE ? ORDER BY key",
                          (f"{prefix}%",)).fetchall()
        return [{"key": row["key"], "value": row["value"]} for row in rows]


    def delete_meta(self, key):
        """key 为状态元数据键；删除并返回是否存在。"""
        cursor = self._db.execute("DELETE FROM meta WHERE key=?", (key,))
        return cursor.rowcount == 1


    def set_session(self, user_id, session_id):
        """user_id/session_id 为路由键值；原子写入并更新时间。"""
        self._db.execute("BEGIN IMMEDIATE")
        try:
            self._db.execute("INSERT INTO route(user_id,session_id,updated_at) VALUES(?,?,?) "
                       "ON CONFLICT(user_id) DO UPDATE SET session_id=excluded.session_id,updated_at=excluded.updated_at",
                       (user_id, session_id, int(time.time() * 1000)))
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise
        return True


    def context_epoch(self, user_id):
        """user_id 为用户标识；返回上下文代次。"""
        try:
            value = int(self.get_meta(f"context_epoch:{user_id}") or "0")
        except ValueError:
            value = 0
        return max(0, value)


    def session_id_for(self, user_id):
        """user_id 为用户标识；生成不会复用旧上下文的会话 ID。"""
        epoch = self.context_epoch(user_id)
        return f"weixin-{user_id}" if epoch <= 0 else f"weixin-{user_id}-c{epoch}"


    def bump_context_epoch(self, user_id):
        """user_id 为用户标识；递增并返回新的上下文代次。"""
        value = self.context_epoch(user_id) + 1
        self.set_meta(f"context_epoch:{user_id}", str(value))
        return value


    def clear_session(self, user_id):
        """user_id 为用户标识；清除路由但保留历史会话文件。"""
        cursor = self._db.execute("DELETE FROM route WHERE user_id=?", (user_id,))
        return cursor.rowcount == 1


    def list_users(self):
        """无参数；按最近更新时间列出已路由用户。"""
        rows = self._db.execute("SELECT user_id FROM route ORDER BY updated_at DESC").fetchall()
        return [row["user_id"] for row in rows]


    def clear_queue(self):
        """无参数；清除所有未完成出站消息，保留历史终态记录。"""
        cursor = self._db.execute(
            "DELETE FROM outbox WHERE status IN ('pending','sending','failed_retryable')")
        return cursor.rowcount


    def put_delivery(self, record):
        """record 为入站投递字段；返回首次登记标志，重复 ID 不覆盖原始载荷。"""
        if not isinstance(record, dict) or not record.get("delivery_id") or not record.get("user_id"):
            raise ValueError("record 必须包含 delivery_id 和 user_id")
        fields = (
            record["delivery_id"], record["user_id"], record.get("session_id"),
            record.get("status", "received"), int(record.get("received_at", int(time.time() * 1000))),
            record.get("context_token"), json.dumps(record.get("payload", record.get("payload_json")),
                                                    ensure_ascii=False) if record.get("payload", record.get("payload_json")) is not None else None,
        )
        self._db.execute("BEGIN IMMEDIATE")
        try:
            cursor = self._db.execute(
                "INSERT OR IGNORE INTO delivery(delivery_id,user_id,session_id,status,received_at,context_token,payload_json) "
                "VALUES(?,?,?,?,?,?,?)", fields)
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise
        return cursor.rowcount == 1


    def get_delivery(self, delivery_id):
        """delivery_id 为稳定投递 ID；返回完整状态。"""
        return self.row_json(self._db.execute("SELECT * FROM delivery WHERE delivery_id=?", (delivery_id,)).fetchone())


    def delivery_context_token(self, delivery_id):
        """delivery_id 为入站投递 ID；返回其上下文令牌。"""
        row = self._db.execute("SELECT context_token FROM delivery WHERE delivery_id=?", (delivery_id,)).fetchone()
        return row["context_token"] if row and row["context_token"] else None


    def update_delivery(self, delivery_id, status, patch=None):
        """delivery_id/status 为状态迁移；patch 只允许更新已知状态字段。"""
        allowed = {"session_id", "injected_at", "last_error", "attempt", "context_token", "payload_json"}
        values = {"status": status}
        if isinstance(patch, dict):
            values.update({key: value for key, value in patch.items() if key in allowed})
        if patch and patch.get("increment_attempt"):
            values["attempt"] = int((self.get_delivery(delivery_id) or {}).get("attempt", 0)) + 1
        if not values:
            return False
        assignments = ", ".join(f"{key}=?" for key in values)
        params = list(values.values()) + [delivery_id]
        self._db.execute("BEGIN IMMEDIATE")
        try:
            cursor = self._db.execute(f"UPDATE delivery SET {assignments} WHERE delivery_id=?", params)
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise
        return cursor.rowcount == 1


    def latest_user(self):
        """db 为状态连接；返回最近入站消息的用户标识。"""
        row = self._db.execute("SELECT user_id FROM delivery ORDER BY received_at DESC LIMIT 1").fetchone()
        return row["user_id"] if row else None


    def list_unfinished_deliveries(self, limit=200):
        """limit 为最多返回条数；返回尚未完成或可重试的投递。"""
        rows = self._db.execute(
            "SELECT * FROM delivery WHERE status IN ('received','routing','failed_retryable') "
            "ORDER BY received_at LIMIT ?", (max(1, int(limit)),)).fetchall()
        return [self.row_json(row) for row in rows]


    def batch_committable(self, delivery_ids):
        """delivery_ids 为一批投递 ID；只有全部进入可提交状态才返回真。"""
        ids = [str(item) for item in delivery_ids]
        if not ids:
            return True
        marks = ",".join("?" for _ in ids)
        row = self._db.execute(
            f"SELECT COUNT(*) AS pending FROM delivery WHERE delivery_id IN ({marks}) "
            "AND status NOT IN ('injected','control_applied','failed_terminal')", ids).fetchone()
        return int(row["pending"]) == 0


    def _outbox_json(self, row):
        """row 为 outbox 行；转换为远程客户端使用的稳定字段。"""
        if row is None:
            return None
        result = {key: value for key, value in dict(row).items() if value is not None}
        try:
            result["sent_parts"] = json.loads(result.pop("sent_parts_json") or "[]")
        except json.JSONDecodeError:
            result["sent_parts"] = []
        return result


    def enqueue_outbox(self, value):
        """value 为出站消息字段；按会话分配单调 sequence 并幂等落库。"""
        required = ("session_id", "user_id", "kind", "text")
        if not isinstance(value, dict) or any(not value.get(key) for key in required):
            raise ValueError("outbox input 必须包含 session_id、user_id、kind、text")
        now = int(time.time() * 1000)
        self._db.execute("BEGIN IMMEDIATE")
        try:
            last = self._db.execute("SELECT COALESCE(MAX(sequence),0) AS n FROM outbox WHERE session_id=?",
                              (value["session_id"],)).fetchone()["n"]
            sequence = int(last) + 1
            outbound_id = f'{value["session_id"]}:{sequence}'
            client_id = value.get("client_id")
            if not client_id:
                fingerprint = json.dumps({
                    "session_id": value["session_id"],
                    "user_id": value["user_id"],
                    "kind": value["kind"],
                    "text": value["text"],
                    "turn": value.get("turn"),
                    "context_token": value.get("context_token"),
                }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                client_id = "dsh-" + hashlib.sha256(fingerprint).hexdigest()[:32]
            existing = self._db.execute(
                "SELECT * FROM outbox WHERE client_id=? ORDER BY sequence LIMIT 1",
                (client_id,),
            ).fetchone()
            if existing is not None:
                self._db.execute("COMMIT")
                return self._outbox_json(existing)
            self._db.execute(
                "INSERT INTO outbox(outbound_id,session_id,user_id,turn,sequence,kind,text,context_token,client_id,status,attempt,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,'pending',0,?)",
                (outbound_id, value["session_id"], value["user_id"], value.get("turn"), sequence,
                 value["kind"], value["text"], value.get("context_token"), client_id, now))
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise
        return self._outbox_json(self._db.execute("SELECT * FROM outbox WHERE outbound_id=?", (outbound_id,)).fetchone())


    def get_outbox(self, outbound_id):
        """outbound_id 为出站消息 ID；返回完整记录。"""
        return self._outbox_json(self._db.execute("SELECT * FROM outbox WHERE outbound_id=?", (outbound_id,)).fetchone())


    def next_outbox(self, session_id, now=None):
        """session_id 为会话；返回下一条到期的待发送消息。"""
        now = int(now if now is not None else time.time() * 1000)
        row = self._db.execute(
            "SELECT * FROM outbox WHERE session_id=? AND "
            "(status='pending' OR (status='failed_retryable' AND (next_retry_at IS NULL OR next_retry_at<=?))) "
            "ORDER BY (turn IS NULL), sequence LIMIT 1", (session_id, now)).fetchone()
        return self._outbox_json(row)


    def next_outbox_per_session(self, now=None):
        """now 为当前时间；每个会话只返回一条优先待发送消息。"""
        now = int(now if now is not None else time.time() * 1000)
        rows = self._db.execute(
            "SELECT * FROM outbox WHERE status='pending' OR (status='failed_retryable' AND "
            "(next_retry_at IS NULL OR next_retry_at<=?)) ORDER BY session_id,(turn IS NULL),sequence", (now,)).fetchall()
        seen = set()
        result = []
        for row in rows:
            if row["session_id"] in seen:
                continue
            seen.add(row["session_id"])
            result.append(self._outbox_json(row))
        return result


    def list_pending_outbox(self, limit=500):
        """limit 为最多返回条数；列出崩溃恢复所需的出站消息。"""
        rows = self._db.execute(
            "SELECT * FROM outbox WHERE status IN ('pending','sending','failed_retryable') "
            "ORDER BY session_id,sequence LIMIT ?", (max(1, int(limit)),)).fetchall()
        return [self._outbox_json(row) for row in rows]


    def mark_outbox(self, outbound_id, action, args):
        """action 为发送状态操作；按已定义状态迁移更新出站记录。"""
        if action == "sending":
            self._db.execute("UPDATE outbox SET status='sending',attempt=attempt+1 WHERE outbound_id=?", (outbound_id,))
        elif action == "part_sent":
            row = self._db.execute("SELECT sent_parts_json FROM outbox WHERE outbound_id=?", (outbound_id,)).fetchone()
            if row is None:
                return False
            parts = json.loads(row["sent_parts_json"] or "[]")
            index = int(args.get("index", 0))
            if index not in parts:
                parts.append(index)
                parts.sort()
                self._db.execute("UPDATE outbox SET sent_parts_json=? WHERE outbound_id=?",
                           (json.dumps(parts), outbound_id))
        elif action == "sent":
            self._db.execute("UPDATE outbox SET status='sent',sent_at=?,last_error=NULL WHERE outbound_id=?",
                       (int(time.time() * 1000), outbound_id))
        elif action == "failed":
            status = args["status"]
            if status not in ("failed_retryable", "failed_terminal"):
                raise ValueError("非法 outbox 失败状态")
            self._db.execute("UPDATE outbox SET status=?,last_error=?,next_retry_at=? WHERE outbound_id=?",
                       (status, args.get("error", ""), args.get("nextRetryAt"), outbound_id))
        else:
            raise ValueError("未知 outbox 操作")
        return True


    def parked_results(self, limit=20):
        """limit 为最多返回条数；读取尚未送达的通知类结果。"""
        rows = self._db.execute(
            "SELECT outbound_id,sequence,text,created_at FROM outbox WHERE turn IS NULL "
            "AND status IN ('pending','failed_retryable','failed_terminal') ORDER BY sequence LIMIT ?",
            (max(1, int(limit)),)).fetchall()
        return [dict(row) for row in rows]


    def bind_turn_context(self, value):
        """value 为会话轮次绑定字段；写入或覆盖指定 turn。"""
        self._db.execute(
            "INSERT INTO turn_context(session_id,turn,delivery_id,user_id,context_token,created_at) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(session_id,turn) DO UPDATE SET delivery_id=excluded.delivery_id,user_id=excluded.user_id,"
            "context_token=excluded.context_token",
            (value["session_id"], int(value["turn"]), value["delivery_id"], value["user_id"],
             value.get("context_token"), int(time.time() * 1000)))
        return True


    def get_turn_context(self, session_id, turn):
        """session_id/turn 为会话轮次键；返回上下文绑定。"""
        row = self._db.execute("SELECT delivery_id,user_id,context_token FROM turn_context WHERE session_id=? AND turn=?",
                         (session_id, int(turn))).fetchone()
        return dict(row) if row else None


    def latest_delivery_for_session(self, session_id):
        """session_id 为会话；返回最近一条已处理入站投递。"""
        row = self._db.execute(
            "SELECT * FROM delivery WHERE session_id=? AND status IN ('injected','control_applied') "
            "ORDER BY received_at DESC LIMIT 1", (session_id,)).fetchone()
        return self.row_json(row)


    def get_lease(self):
        """无参数；返回当前消费者租约。"""
        row = self._db.execute("SELECT owner_id,pid,heartbeat_at,account_id,process_started_at FROM consumer_lease WHERE id=1").fetchone()
        return dict(row) if row else None


    def try_acquire_lease(self, value):
        """value 为 owner_id、pid、启动时间、账号和陈旧时长；原子取得唯一租约。"""
        now = int(time.time() * 1000)
        self._db.execute("BEGIN IMMEDIATE")
        try:
            existing = self.get_lease()
            if existing is not None:
                # 服务端不能可靠判断远程客户端 PID 是否存活；由 owner_id 和 stale_ms 控制接管。
                if now - int(existing["heartbeat_at"]) <= int(value.get("stale_ms", 30000)):
                    self._db.execute("COMMIT")
                    return False
            self._db.execute(
                "INSERT INTO consumer_lease(id,owner_id,pid,process_started_at,account_id,acquired_at,heartbeat_at) "
                "VALUES(1,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET owner_id=excluded.owner_id,pid=excluded.pid,"
                "process_started_at=excluded.process_started_at,account_id=excluded.account_id,"
                "acquired_at=excluded.acquired_at,heartbeat_at=excluded.heartbeat_at",
                (value["owner_id"], int(value.get("pid", 0)), int(value.get("process_started_at", 0)),
                 value.get("account_id", ""), now, now))
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise
        return True


    def heartbeat_lease(self, owner_id):
        """owner_id 为租约所有者；仅持有者可以续租。"""
        cursor = self._db.execute("UPDATE consumer_lease SET heartbeat_at=? WHERE id=1 AND owner_id=?",
                            (int(time.time() * 1000), owner_id))
        return cursor.rowcount == 1


    def release_lease(self, owner_id):
        """owner_id 为租约所有者；释放自身租约。"""
        self._db.execute("DELETE FROM consumer_lease WHERE id=1 AND owner_id=?", (owner_id,))
        return True


    def latest_received_at(self):
        """返回最近入站时间，空账本返回零。"""
        row = self._db.execute("SELECT MAX(received_at) AS last FROM delivery").fetchone()
        return row["last"] or 0

    def queue_counts(self):
        """返回入站与出站的状态计数。"""
        return {
            "delivery": {row["status"]: row["n"] for row in self._db.execute(
                "SELECT status,COUNT(*) AS n FROM delivery GROUP BY status").fetchall()},
            "outbox": {row["status"]: row["n"] for row in self._db.execute(
                "SELECT status,COUNT(*) AS n FROM outbox GROUP BY status").fetchall()},
        }

    def snapshot(self):
        """返回路由、租约与队列的只读计数。"""
        return {
            "cursor_len": len(self.get_cursor()),
            "routes": {"users": self._db.execute("SELECT COUNT(*) AS n FROM route").fetchone()["n"],
                       "sessions": self._db.execute("SELECT COUNT(DISTINCT session_id) AS n FROM route").fetchone()["n"]},
            **self.queue_counts(),
            "lease": self.get_lease(),
        }

    def diagnostics(self):
        """无参数；返回诊断所需的队列、投递和租约元数据。"""
        data = self.snapshot()
        if data["lease"]:
            data["lease"].pop("account_id", None)
        latest = self._db.execute(
            "SELECT status,received_at FROM delivery ORDER BY received_at DESC LIMIT 1").fetchone()
        return {**data, "schemaVersion": self.get_meta("schema_version"),
                "queue": [dict(row) for row in self._db.execute(
                    "SELECT status,kind,COUNT(*) AS n FROM outbox GROUP BY status,kind ORDER BY status,kind")],
                "recent": [dict(row) for row in self._db.execute(
                    "SELECT sequence,status,kind,turn,attempt,length(last_error)>0 AS has_error "
                    "FROM outbox WHERE status <> 'sent' ORDER BY sequence DESC LIMIT 10")],
                "latestDelivery": dict(latest) if latest else None}

    def prune_parked_results(self, max_age, now=None):
        """max_age 为保留毫秒数；now 为可选当前时间，返回删除数。"""
        cutoff = int(now if now is not None else time.time() * 1000) - int(max_age)
        cursor = self._db.execute(
            "DELETE FROM outbox WHERE turn IS NULL AND status IN "
            "('pending','failed_retryable','failed_terminal') AND client_id NOT LIKE 'task-%' AND created_at < ?", (cutoff,))
        return cursor.rowcount

    def trim_pending_notices(self, session_id, keep=3):
        """session_id 为会话；keep 为最多保留的待发通知数，返回删除数。"""
        cursor = self._db.execute(
            "DELETE FROM outbox WHERE outbound_id IN (SELECT outbound_id FROM outbox "
            "WHERE session_id=? AND status='pending' AND turn IS NULL AND client_id NOT LIKE 'task-%' "
            "ORDER BY sequence DESC LIMIT -1 OFFSET ?)", (session_id, max(0, int(keep))))
        return cursor.rowcount

    def prune_turn_context(self, session_id, keep=20):
        """session_id 为会话；只保留最近 keep 条轮次记录。"""
        self._db.execute(
            "DELETE FROM turn_context WHERE session_id=? AND turn NOT IN "
            "(SELECT turn FROM turn_context WHERE session_id=? ORDER BY turn DESC LIMIT ?)",
            (session_id, session_id, max(0, int(keep))))
        return True
