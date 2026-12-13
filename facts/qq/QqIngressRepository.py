"""功能：Facts独占QQ原始入站事件、幂等接收及Core消费确认。
实现：同一账号/平台消息ID只接收一次；确认后清除正文，保留去重回执，不建立Channels本地库。
注册参数：database为Facts QQ所属SqlDatabase；默认每次最多返回32条，按接收序号排序。
"""
import json
import time
from contextlib import contextmanager


class QqIngressRepository:
    """平台已交付但Core尚未接收的消息在Facts持久化，不依赖进程内列表。"""

    def __init__(self, database):
        """database为所属Facts QQ数据库连接工厂，仅管理qq_ingress表。"""
        self.database = database

    @contextmanager
    def _session(self):
        """无参数；建表幂等，操作成功提交，异常回滚并关闭连接。"""
        with self.database.session() as db:
            db.execute("CREATE TABLE IF NOT EXISTS qq_ingress (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                       "account TEXT NOT NULL, event_id TEXT NOT NULL, event_json TEXT NOT NULL, "
                       "accepted_at INTEGER NOT NULL, ack_at INTEGER NOT NULL DEFAULT 0, "
                       "UNIQUE(account,event_id))")
            db.execute("CREATE INDEX IF NOT EXISTS qq_ingress_pending ON qq_ingress(account,ack_at,id)")
            yield db

    @staticmethod
    def _account(value):
        """value为所属QQ应用ID；禁止空账号把多机器人消息混在一起。"""
        if not isinstance(value, str) or not 1 <= len(value) <= 128:
            raise ValueError("QQ入站账号无效")
        return value

    def accept(self, args):
        """args含account及event(t/d)；按平台消息ID原子接收，重放返回同一序号。"""
        account = self._account(args.get("account"))
        event = args.get("event")
        if (not isinstance(event, dict) or event.get("t") not in ("C2C_MESSAGE_CREATE", "GROUP_AT_MESSAGE_CREATE")
                or not isinstance(event.get("d"), dict)):
            raise ValueError("QQ入站事件无效")
        key = event["d"].get("id")
        if not isinstance(key, str) or not 1 <= len(key) <= 300:
            raise ValueError("QQ平台消息ID无效")
        with self._session() as db:
            db.execute("INSERT OR IGNORE INTO qq_ingress(account,event_id,event_json,accepted_at) VALUES(?,?,?,?)",
                       (account, key, json.dumps(event, ensure_ascii=False), int(time.time() * 1000)))
            row = db.execute("SELECT id,ack_at FROM qq_ingress WHERE account=? AND event_id=?", (account, key)).fetchone()
            return {"id": row[0], "acknowledged": row[1] != 0}

    def pending(self, args):
        """args含account与可选limit；只返回尚未由Core确认的完整事件。"""
        account = self._account(args.get("account"))
        limit = args.get("limit", 32)
        if type(limit) is not int or not 1 <= limit <= 128:
            raise ValueError("QQ入站批量大小无效")
        with self._session() as db:
            rows = db.execute("SELECT id,event_json FROM qq_ingress WHERE account=? AND ack_at=0 ORDER BY id LIMIT ?",
                              (account, limit)).fetchall()
        return {"events": [{"id": row[0], "event": json.loads(row[1])} for row in rows]}

    def acknowledge(self, args):
        """args含account/id；只确认同一账号的一条事件，正文立即清除，重复确认幂等。"""
        account, key = self._account(args.get("account")), args.get("id")
        if type(key) is not int or key <= 0:
            raise ValueError("QQ入站回执无效")
        with self._session() as db:
            db.execute("UPDATE qq_ingress SET ack_at=?,event_json='{}' WHERE account=? AND id=? AND ack_at=0",
                       (int(time.time() * 1000), account, key))
            row = db.execute("SELECT ack_at FROM qq_ingress WHERE account=? AND id=?", (account, key)).fetchone()
        if row is None:
            raise ValueError("QQ入站记录不存在")
        return {"acknowledged": row[0] != 0}
