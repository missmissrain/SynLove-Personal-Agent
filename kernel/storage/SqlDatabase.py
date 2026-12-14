"""功能：内核通用数据库入口，统一连接、事务、只读与 schema 迁移。

实现：包装 sqlite3；读操作可走只读 URI，写完自动提交，异常回滚；
      migrations 为幂等建表语句列表，重复执行不报错。
注册参数：path 为库文件；read_only 控制只读；timeout 为忙等秒数。
"""

import sqlite3
from contextlib import contextmanager
from pathlib import Path


class SqlDatabase:
    """一个库文件的唯一连接工厂；业务仓储通过它取连接，不直接 import sqlite3。"""

    NAMED_ROW = sqlite3.Row
    ERROR = sqlite3.Error

    def __init__(self, path, read_only=False, timeout=8.0, row_factory=None, isolation_level="",
                 check_same_thread=True):
        """path 为库文件路径；read_only 为真时只允许查询；timeout 为锁等待秒数；
        row_factory 控制行格式；isolation_level 为 None 时保留显式事务所需的自动提交模式；
        check_same_thread 控制 SQLite 连接线程归属，跨线程使用必须由上层锁保护。"""
        self.path = Path(path)
        self.read_only = bool(read_only)
        self.timeout = float(timeout)
        self.row_factory = row_factory
        self.isolation_level = isolation_level
        self.check_same_thread = bool(check_same_thread)

    def connect(self):
        """无参数；返回 sqlite3 连接；只读模式使用 URI，避免误写。"""
        if self.read_only:
            connection = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro",
                                         uri=True, timeout=self.timeout, isolation_level=self.isolation_level,
                                         check_same_thread=self.check_same_thread)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(str(self.path), timeout=self.timeout,
                                         isolation_level=self.isolation_level,
                                         check_same_thread=self.check_same_thread)
        if self.row_factory is not None:
            connection.row_factory = self.row_factory
        return connection

    @contextmanager
    def session(self):
        """无参数；自动提交/回滚的写会话，退出时关闭连接。"""
        connection = self.connect()
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    @contextmanager
    def snapshot(self):
        """无参数；只读会话，退出时关闭连接。"""
        connection = self.connect()
        try:
            yield connection
        finally:
            connection.close()

    def migrate(self, statements):
        """statements 为幂等迁移语句；整批在同一事务中执行，成功时返回条数。"""
        with self.session() as connection:
            connection.execute("BEGIN")
            for statement in statements:
                connection.execute(statement)
        return len(statements)
