"""功能：提供服务幂等操作记录的唯一 SQLite 仓储。

实现：负责 operations 表初始化、请求摘要去重、状态写入和过期清理；业务服务只调用方法，
不直接管理连接、事务或 SQL。未完成的 running 操作在启动时标为 unknown，禁止自动重放。
注册参数：path 为服务专属数据库路径；timeout 为事务锁等待秒数。
"""

import hashlib
import json
import time

from kernel.storage.Repository import Repository
from kernel.storage.SqlDatabase import SqlDatabase


class OperationRepository(Repository):
    """服务幂等操作的 SQL 与事务边界。"""

    def __init__(self, path, timeout=10):
        """path 为服务专属数据库；timeout 为写事务等待秒数。"""
        super().__init__(SqlDatabase(path, timeout=timeout))
        self.database.migrate([
            "CREATE TABLE IF NOT EXISTS operations "
            "(id TEXT PRIMARY KEY, hash TEXT NOT NULL, state TEXT NOT NULL, "
            "result TEXT, created REAL NOT NULL)",
            "UPDATE operations SET state='unknown' WHERE state='running'",
        ])

    def begin(self, key, payload):
        """key 为稳定请求 ID、payload 为请求对象；返回旧结果或 None，并原子占用新请求。"""
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with self.database.session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT hash,state,result FROM operations WHERE id=?", (key,)).fetchone()
            if row:
                if row[0] != digest:
                    raise ValueError("requestId 已用于其他请求")
                return {"id": key, "state": row[1], "result": json.loads(row[2]) if row[2] else None}
            connection.execute("INSERT INTO operations VALUES (?,?, 'running',NULL,?)", (key, digest, time.time()))
        return None

    def finish(self, key, result, state="done"):
        """key 为请求 ID、result 为结构化结果；state 只允许 done 或 unknown。"""
        if state not in ("done", "unknown"):
            raise ValueError("非法操作终态")
        self.execute("UPDATE operations SET state=?,result=? WHERE id=?",
                     (state, json.dumps(result, ensure_ascii=False), key))

    def abort_unsubmitted(self, key):
        """key 为尚未进入执行池的请求 ID；仅在提交失败时撤销占位，以便同日重试。"""
        self.execute("DELETE FROM operations WHERE id=? AND state='running'", (key,))

    def get(self, key):
        """key 为请求 ID；返回状态和结果，缺失返回 None。"""
        rows = self.query("SELECT state,result FROM operations WHERE id=?", (key,))
        if not rows:
            return None
        return {"id": key, "state": rows[0]["state"],
                "result": json.loads(rows[0]["result"]) if rows[0]["result"] else None}

    def expire_results(self, cutoff):
        """cutoff 为秒级时间戳；清理已完成结果正文，保留 ID 与摘要防止重放。"""
        self.execute("UPDATE operations SET state='expired',result=NULL "
                     "WHERE state='done' AND created<?", (cutoff,))
