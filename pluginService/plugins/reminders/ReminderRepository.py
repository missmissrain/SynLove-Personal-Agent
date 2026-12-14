"""功能：提醒插件唯一仓储，管理提醒记录和只读展示。
实现：通过 kernel.storage.SqlDatabase 操作所属数据库，保持旧表及字段兼容。
注册参数：path 为提醒库路径；不读取其他服务库；写入时按需建表。
"""

from pathlib import Path
from kernel.storage.SqlDatabase import SqlDatabase


class ReminderRepository:
    """提醒数据只在本插件内访问。"""

    def __init__(self, path):
        """path 为所属库文件；只保存连接工厂，不在发现工具时创建数据库。"""
        self.path = Path(path)
        self.db = SqlDatabase(self.path)

    def prepare(self):
        """无参数；幂等建立兼容旧版本的提醒表。"""
        self.db.migrate(["CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                         "text TEXT NOT NULL,next_at TEXT NOT NULL,daily_at TEXT,"
                         "status TEXT NOT NULL DEFAULT 'pending',created_at TEXT NOT NULL,fired_at TEXT)"])

    def add(self, text, next_at, daily, created):
        """text/next_at/daily/created 为已校验内容与时间；事务写入后返回主键。"""
        self.prepare()
        with self.db.session() as conn:
            return conn.execute("INSERT INTO reminders(text,next_at,daily_at,status,created_at) "
                                "VALUES(?,?,?,'pending',?)", (text, next_at, daily, created)).lastrowid

    def pending(self, now=None):
        """now 可选到期时间；返回待处理记录，默认按下次时间和主键排序。"""
        if not self.path.is_file():
            return []
        with SqlDatabase(self.path, read_only=True).snapshot() as conn:
            return conn.execute("SELECT id,text,next_at,daily_at FROM reminders WHERE status='pending'"
                                + (" AND next_at<=?" if now else "") + " ORDER BY next_at,id",
                                (now,) if now else ()).fetchall()

    def remove(self, key):
        """key 为已校验正整数；删除对应记录，缺库或缺记录返回假。"""
        if not self.path.is_file():
            return False
        with self.db.session() as conn:
            return conn.execute("DELETE FROM reminders WHERE id=?", (key,)).rowcount > 0

    def reschedule(self, key, next_at, daily):
        """key 为待触发提醒 ID，next_at/daily 为已校验的新规则。返回是否更新。"""
        if not self.path.is_file():
            return False
        with self.db.session() as conn:
            return conn.execute("UPDATE reminders SET next_at=?,daily_at=? WHERE id=? AND status='pending'",
                                (next_at, daily, key)).rowcount > 0

    def complete(self, key, now, next_at=None):
        """key/now 为成功投递记录与时间；next_at 有值时推进每日提醒，否则标完成。"""
        with self.db.session() as conn:
            conn.execute("UPDATE reminders SET status=?,next_at=COALESCE(?,next_at),fired_at=? "
                         "WHERE id=? AND status='pending'",
                         ("pending" if next_at else "done", next_at, now, key))

    def snapshot(self):
        """无参数；从同一只读事务返回有界提醒列表、总量及最近投递时间。"""
        if not self.path.is_file():
            return {"total": 0, "rows": [], "events": []}
        with SqlDatabase(self.path, read_only=True, timeout=2).snapshot() as conn:
            conn.execute("BEGIN")
            rows = conn.execute("SELECT id,text,next_at,daily_at FROM reminders WHERE status='pending' "
                                "ORDER BY next_at,id LIMIT 20").fetchall()
            total = conn.execute("SELECT COUNT(*) FROM reminders WHERE status='pending'").fetchone()[0]
            events = conn.execute("SELECT id,fired_at FROM reminders WHERE fired_at IS NOT NULL "
                                  "ORDER BY fired_at DESC,id DESC LIMIT 4").fetchall()
            return {"total": total,
                    "rows": [dict(zip(("id", "text", "next_at", "daily_at"), row)) for row in rows],
                    "events": [dict(zip(("id", "fired_at"), row)) for row in events]}
