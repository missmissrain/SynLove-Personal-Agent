"""功能：微信状态库的仓储门面——新代码只准通过本类读写投递、出站、会话与租约。

实现：使用统一 SQL 层，保持旧库的 WAL、完整同步和显式事务语义。
注册参数：path 默认取 SYNLOVE_STATE_DB 或 runtime/weixin-state.db；timeout 默认 8 秒。
"""

import os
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

    def diagnostics(self):
        """无参数；在只读事务内导出一致快照，不创建或迁移状态库。"""
        database = SqlDatabase(self.database.path, read_only=True, timeout=self.database.timeout,
                               row_factory=SqlDatabase.NAMED_ROW)
        with database.snapshot() as connection:
            connection.execute("BEGIN")
            return StateSession(connection).diagnostics()
