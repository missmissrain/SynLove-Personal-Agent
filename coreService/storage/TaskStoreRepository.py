"""功能：仅供 Core 服务提供所属任务库的只读查询。

实现：所有 SQLite 连接经 SqlDatabase 建立；本类只读查询任务状态和近期请求，
不创建表、不写入任务库，Core 仍拥有任务数据与状态变更。
注册参数：path 为 taskStore.sqlite 路径；timeout 为只读连接等待秒数。
"""

from pathlib import Path

from kernel.storage.Repository import Repository
from kernel.storage.SqlDatabase import SqlDatabase


class TaskStoreRepository(Repository):
    """Core 所属只读任务仓储，跨服务调用方使用 CoreTaskClient。"""

    def __init__(self, path, timeout=5):
        """path 为 Core 任务库路径；timeout 为 SQLite 只读连接等待秒数。"""
        super().__init__(SqlDatabase(Path(path), read_only=True, timeout=timeout))

    def find_by_origin(self, delivery):
        """delivery 为注入编号；返回最新匹配任务的 (id, state)，没有则返回 None。"""
        if not delivery:
            return None
        rows = self.query(
            "SELECT id, state FROM agentTasks WHERE origin LIKE ? ORDER BY created DESC LIMIT 1",
            ("%" + str(delivery) + "%",),
        )
        if not rows:
            return None
        return rows[0]["id"], rows[0]["state"]

    def recent_requests(self, since_ms, limit=400):
        """since_ms 为毫秒时间戳；返回近期任务的 (created, origin, request) 列表。"""
        limit = max(1, min(2000, int(limit)))
        rows = self.query(
            "SELECT created, origin, request FROM agentTasks "
            "WHERE created >= ? ORDER BY created DESC LIMIT ?",
            (int(since_ms), limit),
        )
        return [(row["created"], row["origin"], row["request"]) for row in rows]

    def active_count(self):
        """无参数；返回排队、运行或取消中的任务数量。"""
        return int(self.scalar(
            "SELECT COUNT(*) FROM agentTasks WHERE state IN ('queued','running','cancelling')",
            default=0,
        ) or 0)

    def updated_between(self, since_ms, until_ms, limit=1000):
        """since_ms/until_ms 为更新时间窗口毫秒值；返回有界任务摘要字典列表。"""
        limit = max(1, min(5000, int(limit)))
        return self.query(
            "SELECT id, request, result, error, notice, updated, progress FROM agentTasks "
            "WHERE updated >= ? AND updated < ? ORDER BY updated LIMIT ?",
            (int(since_ms), int(until_ms), limit),
        )

    def progress_count(self, task_id):
        """task_id 为 Core 任务编号；返回该任务保留的中间进度记录条数。"""
        if not task_id:
            return 0
        path = self.database.path.parent / "progress" / (str(task_id) + ".jsonl")
        if not path.is_file():
            return 0
        try:
            return sum(1 for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
                       if line.strip().startswith("{"))
        except OSError:
            return 0
