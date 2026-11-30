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

    def __init__(self, path, read_only=False, timeout=8.0):
        """path 为库文件路径；read_only 为真时只允许查询；timeout 为锁等待秒数。"""
        self.path = Path(path)
        self.read_only = bool(read_only)
        self.timeout = float(timeout)

    def connect(self):
        """无参数；返回 sqlite3 连接；只读模式使用 URI，避免误写。"""
        if self.read_only:
            return sqlite3.connect("file:%s?mode=ro" % self.path.as_posix().replace("\\", "/"),
                                   uri=True, timeout=self.timeout)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.path), timeout=self.timeout)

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
        """statements 为幂等建表语句；逐条执行，返回执行条数。"""
        with self.session() as connection:
            for statement in statements:
                connection.execute(statement)
        return len(statements)
