"""功能：在事实服务内读取微信收发状态快照。

实现：只读打开微信状态库，统计 delivery/outbox 并计算活动窗口；调用方不接触 SQLite。
注册参数：root 为主项目根目录；db_path 可选，默认 runtime/dsh/weixin-state.db。
"""

import sqlite3
import time
from pathlib import Path


class WeixinChannelFact:
    """Facts 服务内的微信状态采集器。"""

    active_window = 300

    def __init__(self, root, db_path=None):
        """root 为主项目根目录；db_path 指定只读微信状态库。"""
        self.root = Path(root)
        self.db_path = Path(db_path) if db_path else self.root / "runtime/dsh/weixin-state.db"

    def snapshot(self):
        """无参数；返回微信连接、投递队列与最近活动事实。"""
        now = time.time()
        value = {"connected": False, "db": self.db_path.name, "delivery": {}, "outbox": {}}
        if not self.db_path.is_file():
            value["reason"] = "数据库不存在"
            return value
        try:
            uri = "file:%s?mode=ro" % self.db_path.as_posix()
            with sqlite3.connect(uri, uri=True, timeout=2) as db:
                db.row_factory = sqlite3.Row
                for table, key in (("delivery", "delivery"), ("outbox", "outbox")):
                    try:
                        rows = db.execute("SELECT status, COUNT(*) AS n FROM %s GROUP BY status" % table).fetchall()
                        value[key] = {str(row["status"]): int(row["n"]) for row in rows}
                    except sqlite3.Error:
                        value[key] = {}
                latest = db.execute("SELECT MAX(received_at) AS last FROM delivery").fetchone()
                last = latest["last"] if latest and latest["last"] else 0
            age = max(0.0, now - float(last)) if last else None
            value.update({"connected": age is not None and age <= self.active_window,
                          "lastEventAgeSeconds": int(age) if age is not None else None})
        except sqlite3.Error as error:
            value["error"] = type(error).__name__
        return value
