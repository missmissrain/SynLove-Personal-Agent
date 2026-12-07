"""功能：微信状态库的仓储门面——新代码只准通过本类读写投递、出站、会话与租约。

实现：使用统一 SQL 层，保持旧库的 WAL、完整同步和显式事务语义。
注册参数：path 默认取 SYNLOVE_STATE_DB 或 runtime/weixin-state.db；timeout 默认 8 秒。
"""

import os
import time
from contextlib import closing, contextmanager
from pathlib import Path

from kernel.storage.SqlDatabase import SqlDatabase
from facts.weixin.StateSession import StateSession


class StateRepository:
    """状态库的唯一入口；方法名对应业务动作，不暴露 SQL。"""

    def __init__(self, path=None, timeout=8.0):
        """path 为库文件；timeout 为 SQLite 忙等秒数。"""
        root = Path(__file__).resolve().parents[2]
        self.database = SqlDatabase(
            path or os.environ.get("SYNLOVE_STATE_DB") or root / "runtime/weixin-state.db",
            timeout=timeout, row_factory=SqlDatabase.NAMED_ROW, isolation_level=None)

    @contextmanager
    def session(self, initialize=True):
        """initialize 默认为真并确保表存在；会话退出时关闭连接。"""
        with closing(self.database.connect()) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=FULL")
            session = StateSession(connection)
            if initialize:
                session.ensure_schema()
            yield session

    @contextmanager
    def _snapshot(self):
        """打开只读事务并返回状态会话。"""
        database = SqlDatabase(self.database.path, read_only=True, timeout=self.database.timeout,
                               row_factory=SqlDatabase.NAMED_ROW)
        with database.snapshot() as connection:
            connection.execute("BEGIN")
            yield StateSession(connection)

    def diagnostics(self):
        """在只读事务内导出诊断快照。"""
        with self._snapshot() as state:
            return state.diagnostics()

    def channel_activity(self):
        """返回通道计数及最近入站时间，库缺失时返回 None。"""
        if not self.database.path.is_file():
            return None
        with self._snapshot() as state:
            return {**state.queue_counts(), "last": state.latest_received_at()}

    def import_legacy_routes(self, path):
        """path 为旧 JSON，目标无游标和路由时在一个事务内导入。"""
        if not path.is_file():
            return False
        with self.session() as state:
            return state.import_legacy_routes(path)

    def audit_delivery(self, since_ms, limit=20):
        """since_ms 为入站时间下限毫秒；limit 为失败明细上限，返回脱敏审计汇总。"""
        if not self.database.path.is_file():
            return {"total": 0, "status": {}, "failures": [], "oldest": None, "newest": None}
        with self.session(initialize=False) as session:
            rows = session._db.execute(
                "SELECT status, COUNT(*) AS c FROM delivery WHERE received_at >= ? GROUP BY status",
                (int(since_ms),)).fetchall()
            summary = {"total": 0, "status": {}, "failures": [], "oldest": None, "newest": None}
            for row in rows:
                summary["status"][str(row["status"])] = int(row["c"])
                summary["total"] += int(row["c"])
            rows = session._db.execute(
                "SELECT delivery_id, user_id, status, last_error, received_at "
                "FROM delivery WHERE received_at >= ? AND status != 'injected' "
                "ORDER BY received_at DESC LIMIT ?", (int(since_ms), max(1, int(limit)))).fetchall()
            summary["failures"] = [{"delivery_id": row["delivery_id"],
                                     "user_id": row["user_id"],
                                     "status": row["status"],
                                     "reason": row["last_error"] or "(没有原因记录)",
                                     "received_at": row["received_at"]} for row in rows]
            span = session._db.execute(
                "SELECT MIN(received_at) AS a, MAX(received_at) AS b "
                "FROM delivery WHERE received_at >= ?", (int(since_ms),)).fetchone()
            if span and span["a"]:
                summary["oldest"] = int(span["a"])
                summary["newest"] = int(span["b"])
            return summary

    def release_stuck_deliveries(self, cutoff_ms, error_text):
        """cutoff_ms 为超时边界毫秒；error_text 为补写的重试原因，返回被释放记录。"""
        if not self.database.path.is_file():
            return []
        with self.session(initialize=False) as session:
            rows = session._db.execute(
                "SELECT delivery_id, status FROM delivery "
                "WHERE status IN ('received','routing') AND received_at < ?", (int(cutoff_ms),)).fetchall()
            if rows:
                session._db.execute(
                    "UPDATE delivery SET status='failed_retryable', "
                    "last_error=COALESCE(last_error, ?) "
                    "WHERE status IN ('received','routing') AND received_at < ?",
                    (str(error_text), int(cutoff_ms)))
            return [dict(row) for row in rows]

    def close_interrupted_routing(self):
        """启动恢复时结束被中断的路由，释放等待终态的游标。"""
        with self.session(initialize=False) as session:
            return session._db.execute(
                "UPDATE delivery SET status='failed_terminal', "
                "last_error='stuck in routing before restart (auto recover)' WHERE status='routing'"
            ).rowcount

    def reset_outbox(self, sending_cutoff_ms, retry_cutoff_ms):
        """sending_cutoff_ms/retry_cutoff_ms 为出箱超时边界；返回可重试和终态数量。"""
        if not self.database.path.is_file():
            return {"changed": 0, "dropped": 0}
        with self.session(initialize=False) as session:
            changed = session._db.execute(
                "UPDATE outbox SET status='failed_retryable' "
                "WHERE status='sending' AND created_at < ?", (int(sending_cutoff_ms),)).rowcount
            dropped = session._db.execute(
                "UPDATE outbox SET status='failed_terminal' "
                "WHERE status='failed_retryable' AND created_at < ?", (int(retry_cutoff_ms),)).rowcount
            return {"changed": int(changed), "dropped": int(dropped)}

    def latest_injected_at(self):
        """无参数；返回最近一次成功注入模型的毫秒时间戳。"""
        if not self.database.path.is_file():
            return None
        with self.session(initialize=False) as session:
            row = session._db.execute(
                "SELECT MAX(injected_at) AS t FROM delivery WHERE status='injected'").fetchone()
            return row["t"] if row and row["t"] else None

    def outbound_health(self, now_ms):
        """now_ms 为当前毫秒；返回入站/出站计数和失败原因聚合。"""
        if not self.database.path.is_file():
            return {"inbound": 0, "outbound": 0, "failures": []}
        with self.session(initialize=False) as session:
            inbound = session._db.execute(
                "SELECT COUNT(*) AS c FROM delivery WHERE status='injected' AND injected_at >= ?",
                (int(now_ms) - 30 * 60 * 1000,)).fetchone()["c"]
            outbound = session._db.execute(
                "SELECT COUNT(*) AS c FROM outbox WHERE created_at >= ?",
                (int(now_ms) - 30 * 60 * 1000,)).fetchone()["c"]
            failures = session._db.execute(
                "SELECT last_error AS reason, COUNT(*) AS c FROM outbox "
                "WHERE status='failed_terminal' AND created_at >= ? "
                "GROUP BY last_error ORDER BY c DESC",
                (int(now_ms) - 2 * 3600 * 1000,)).fetchall()
            return {"inbound": int(inbound), "outbound": int(outbound),
                    "failures": [(row["reason"] or "(无原因)", int(row["c"])) for row in failures]}

    def recent_deliveries(self, since_ms, limit=50):
        """since_ms 为入站时间下限毫秒；limit 为返回上限，返回脱敏状态字段。"""
        if not self.database.path.is_file():
            return []
        with self.session(initialize=False) as session:
            rows = session._db.execute(
                "SELECT delivery_id, user_id, status, last_error, received_at, injected_at "
                "FROM delivery WHERE received_at >= ? ORDER BY received_at DESC LIMIT ?",
                (int(since_ms), max(1, int(limit)))).fetchall()
            return [dict(row) for row in rows]

    def recent_failures(self, since_ms, limit=200):
        """since_ms 为失败时间下限毫秒；返回入站和出站终态失败摘要。"""
        if not self.database.path.is_file():
            return []
        with self.session(initialize=False) as session:
            result = []
            for row in session._db.execute(
                    "SELECT delivery_id AS id, last_error AS reason, received_at AS at "
                    "FROM delivery WHERE status='failed_terminal' AND received_at >= ? "
                    "ORDER BY received_at DESC LIMIT ?", (int(since_ms), max(1, int(limit)))):
                result.append({"key": "delivery:" + str(row["id"]), "kind": "入站",
                               "reason": row["reason"] or "未知", "at": row["at"]})
            for row in session._db.execute(
                    "SELECT outbound_id AS id, last_error AS reason, created_at AS at "
                    "FROM outbox WHERE status='failed_terminal' AND created_at >= ? "
                    "ORDER BY created_at DESC LIMIT ?", (int(since_ms), max(1, int(limit)))):
                result.append({"key": "outbox:" + str(row["id"]), "kind": "出站",
                               "reason": row["reason"] or "未知", "at": row["at"]})
            return result[:max(1, int(limit))]

    def clear_nonterminal(self, terminal_statuses, delete=True):
        """terminal_statuses 为保留终态序列；delete 控制是否删除非终态并返回计数。"""
        if not self.database.path.is_file():
            return {"outbox": 0, "delivery": 0}
        statuses = tuple(str(item) for item in terminal_statuses)
        marks = ",".join("?" for _ in statuses)
        with self.session(initialize=False) as session:
            result = {}
            for table in ("outbox", "delivery"):
                try:
                    count = session._db.execute(
                        f"SELECT COUNT(*) AS c FROM {table} WHERE status NOT IN ({marks})", statuses).fetchone()["c"]
                    if delete:
                        session._db.execute(f"DELETE FROM {table} WHERE status NOT IN ({marks})", statuses)
                    result[table] = int(count)
                except Exception:
                    result[table] = 0
            return result

    def reset_debug_state(self, delete=True):
        """delete 为真时清空调试队列和路由；返回清理前各表行数，不触碰长期记忆。"""
        if not self.database.path.is_file():
            return {"outbox": 0, "delivery": 0, "turn_context": 0, "route": 0, "cursor": 0}
        tables = ("outbox", "delivery", "turn_context", "route", "transport_cursor")
        with self.session(initialize=False) as session:
            result = {}
            for table in tables:
                try:
                    result["cursor" if table == "transport_cursor" else table] = int(
                        session._db.execute("SELECT COUNT(*) AS c FROM " + table).fetchone()["c"])
                    if delete:
                        session._db.execute("DELETE FROM " + table)
                except Exception:
                    result["cursor" if table == "transport_cursor" else table] = 0
            return result
