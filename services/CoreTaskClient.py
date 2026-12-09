"""功能：供预演、维护与技能复盘只读查询 Core 任务状态。

实现：服务地址由 ServiceCatalog 提供，HTTP 走 ServiceTransport，客户端不读取 Core 文件或数据库。
注册参数：root 为调用方项目根；config 为可选 Core 服务配置，默认按统一服务目录解析。
"""

import json

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import query_path
from kernel.transport.ServiceTransport import ServiceTransport


class CoreTaskClient:
    """固定任务查询客户端，传输失败和协议失败显式传播。"""

    def __init__(self, root=None, config=None):
        """root 为项目根，config 为可注入 Core 服务端点；不在初始化时访问存储。"""
        self.root, self.config = root, config

    def _query(self, operation, **fields):
        """operation 为固定查询动作，fields 为标量过滤条件；返回 Core 解释后的值。"""
        cfg = self.config if self.config is not None else ServiceCatalog(root=self.root).get_service("core")
        reply = json.loads(ServiceTransport(cfg).request(
            "GET", query_path("/core/tasks", {"operation": operation, **fields})))
        if reply.get("ok") is not True or "value" not in reply:
            raise RuntimeError("Core 任务查询响应无效")
        return reply["value"]

    def find_by_origin(self, delivery):
        """delivery 为注入编号；返回最新匹配任务的编号和状态，没有则为 None。"""
        value = self._query("find_by_origin", delivery=delivery)
        return tuple(value) if value is not None else None

    def recent_requests(self, since_ms, limit=400):
        """since_ms 为起始毫秒时间，limit 为数量上限；返回时间、来源与请求元组列表。"""
        return [tuple(row) for row in self._query("recent_requests", since=since_ms, limit=limit)]

    def active_count(self):
        """无参数；返回 Core 定义的活动任务数量。"""
        return int(self._query("active_count"))

    def updated_between(self, since_ms, until_ms, limit=1000):
        """since_ms/until_ms 为更新时间窗口，limit 为上限；返回任务摘要列表。"""
        return self._query("updated_between", since=since_ms, until=until_ms, limit=limit)

    def progress_count(self, task_id):
        """task_id 为 Core 任务编号；返回任务中间进度记录条数。"""
        return int(self._query("progress_count", task_id=task_id))
