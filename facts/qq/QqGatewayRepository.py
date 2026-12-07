"""功能：事实服务的 QQ 网关租约只读仓储。

实现：通过 kernel.storage.SqlDatabase 只读查询 gateway_lease，屏蔽数据库连接细节。
注册参数：path 为 QQ 租约库路径；timeout 为只读忙等秒数，默认 2 秒。
"""

from pathlib import Path

from kernel.storage.SqlDatabase import SqlDatabase


class QqGatewayRepository:
    """QQ 网关租约的唯一数据库读取入口。"""

    def __init__(self, path, timeout=2.0):
        """path 为租约库文件；timeout 为只读连接忙等秒数。"""
        self.database = SqlDatabase(Path(path), read_only=True, timeout=timeout,
                                    row_factory=SqlDatabase.NAMED_ROW)

    def get(self):
        """无参数；返回 id=1 的租约行，不存在时返回 None。"""
        if not self.database.path.is_file():
            return None
        try:
            with self.database.snapshot() as db:
                return db.execute("SELECT pid, started_at FROM gateway_lease WHERE id = 1").fetchone()
        except (OSError, RuntimeError):
            return None
