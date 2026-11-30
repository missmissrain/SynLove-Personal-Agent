"""功能：仓储基类，所有 SQL 在这里落地，业务层只调方法。

实现：持有 SqlDatabase；提供 query/execute/scalar 三个原语，
      query 返回字典列表，避免各模块各写一遍 cursor.description 映射。
注册参数：database 为 SqlDatabase 实例。
"""


class Repository:
    """单一聚合的读写入口；子类只写 SQL，不碰连接生命周期。"""

    def __init__(self, database):
        """database 为 kernel.storage.SqlDatabase 实例。"""
        self.database = database

    def query(self, sql, params=()):
        """sql/params 为查询语句与参数；返回 [dict]。"""
        with self.database.snapshot() as connection:
            cursor = connection.execute(sql, params)
            columns = [item[0] for item in cursor.description or []]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def scalar(self, sql, params=(), default=None):
        """sql/params 为查询；返回第一行第一列，无结果时返回 default。"""
        rows = self.query(sql, params)
        if not rows:
            return default
        return next(iter(rows[0].values()))

    def execute(self, sql, params=()):
        """sql/params 为写语句；返回受影响行数。"""
        with self.database.session() as connection:
            cursor = connection.execute(sql, params)
            return cursor.rowcount
