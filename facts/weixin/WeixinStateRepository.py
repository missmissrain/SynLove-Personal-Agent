"""功能：事实服务的微信状态只读仓储。

实现：通过 kernel.storage.SqlDatabase 统计 delivery/outbox 和最近收到时间，屏蔽数据库连接细节。
注册参数：path 为微信状态库路径；timeout 为只读忙等秒数，默认 2 秒。
"""

from pathlib import Path

from kernel.storage.SqlDatabase import SqlDatabase


class WeixinStateRepository:
    """微信通道事实的唯一数据库读取入口。"""

    def __init__(self, path, timeout=2.0):
        """path 为微信状态库文件；timeout 为只读连接忙等秒数。"""
        self.database = SqlDatabase(Path(path), read_only=True, timeout=timeout,
                                    row_factory=SqlDatabase.NAMED_ROW)

    def snapshot(self):
        """无参数；返回 delivery/outbox 状态计数和最近接收时间。"""
        if not self.database.path.is_file():
            return None
        try:
            with self.database.snapshot() as db:
                result = {"delivery": {}, "outbox": {}, "last": 0}
                for table, key in (("delivery", "delivery"), ("outbox", "outbox")):
                    try:
                        rows = db.execute("SELECT status, COUNT(*) AS n FROM %s GROUP BY status" % table).fetchall()
                        result[key] = {str(row["status"]): int(row["n"]) for row in rows}
                    except Exception:
                        result[key] = {}
                latest = db.execute("SELECT MAX(received_at) AS last FROM delivery").fetchone()
                result["last"] = latest["last"] if latest and latest["last"] else 0
                return result
        except (OSError, RuntimeError):
            return {"delivery": {}, "outbox": {}, "last": 0, "error": "read_failed"}
