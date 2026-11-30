"""功能：微信状态库的仓储门面——新代码只准通过本类读写投递、出站、会话与租约。

实现：持有 kernel.storage.SqlDatabase，统一连接与 schema；具体 SQL 仍复用 stateService
     已验证的语句函数，避免在迁移期复制两份 SQL；线程内串行，避免同一连接跨线程。
注册参数：path 为状态库路径，默认取 stateService.DB_PATH；timeout 为锁等待秒数。
"""

import sqlite3
import threading
from pathlib import Path

from kernel.storage.SqlDatabase import SqlDatabase
from state import stateService


class StateRepository:
    """状态库的唯一入口；方法名对应业务动作，不暴露 SQL。"""

    def __init__(self, path=None, timeout=8.0):
        """path 为库文件，默认 stateService.DB_PATH；timeout 为 SQLite 忙等秒数。"""
        self.database = SqlDatabase(Path(path or stateService.DB_PATH), timeout=timeout,
                                    row_factory=sqlite3.Row)
        self._lock = threading.RLock()

    def schema(self):
        """无参数；建表并返回是否成功（幂等）。"""
        with self._lock, self.database.session() as connection:
            stateService.ensure_schema(connection)
        return True

    # ---- 游标与元数据
    def cursor(self):
        """无参数；返回轮询游标。"""
        with self._lock, self.database.session() as connection:
            return stateService.get_cursor(connection)

    def set_cursor(self, value):
        """value 为游标字符串；写入并返回是否成功。"""
        with self._lock, self.database.session() as connection:
            stateService.set_cursor(connection, value)
        return True

    def meta(self, key):
        """key 为元数据键；返回字符串值或 None。"""
        with self._lock, self.database.session() as connection:
            return stateService.get_meta(connection, key)

    def set_meta(self, key, value):
        """key/value 为元数据；写入并返回是否成功。"""
        with self._lock, self.database.session() as connection:
            stateService.set_meta(connection, key, value)
        return True

    # ---- 会话路由
    def session_for(self, user_id):
        """user_id 为用户标识；返回会话 ID 或 None。"""
        with self._lock, self.database.session() as connection:
            return stateService.get_session(connection, user_id)

    def set_session(self, user_id, session_id):
        """user_id/session_id 为路由；写入并返回是否成功。"""
        with self._lock, self.database.session() as connection:
            stateService.set_session(connection, user_id, session_id)
        return True

    # ---- 入站投递
    def put_delivery(self, record):
        """record 为投递记录字典；幂等登记并返回结果。"""
        with self._lock, self.database.session() as connection:
            return stateService.put_delivery(connection, record)

    def delivery(self, delivery_id):
        """delivery_id 为投递标识；返回记录字典或 None。"""
        with self._lock, self.database.session() as connection:
            return stateService.get_delivery(connection, delivery_id)

    def update_delivery(self, delivery_id, status, patch=None):
        """delivery_id/status/patch 为期望状态与补丁；返回更新结果。"""
        with self._lock, self.database.session() as connection:
            return stateService.update_delivery(connection, delivery_id, status, patch)

    # ---- 出站队列
    def enqueue_outbox(self, value):
        """value 为出站记录；入队并返回结果。"""
        with self._lock, self.database.session() as connection:
            return stateService.enqueue_outbox(connection, value)

    def next_outbox(self, session_id, now=None):
        """session_id 为会话；返回下一条可发送记录或 None。"""
        with self._lock, self.database.session() as connection:
            return stateService.next_outbox(connection, session_id, now)

    def mark_outbox(self, outbound_id, action, args):
        """outbound_id/action/args 描述状态推进；返回结果。"""
        with self._lock, self.database.session() as connection:
            return stateService.mark_outbox(connection, outbound_id, action, args)

    # ---- 消费者租约
    def lease(self):
        """无参数；返回当前租约或 None。"""
        with self._lock, self.database.session() as connection:
            return stateService.get_lease(connection)

    def acquire_lease(self, value):
        """value 为租约申请；返回是否抢到。"""
        with self._lock, self.database.session() as connection:
            return stateService.try_acquire_lease(connection, value)

    def heartbeat_lease(self, owner_id):
        """owner_id 为租约持有者；续约并返回结果。"""
        with self._lock, self.database.session() as connection:
            return stateService.heartbeat_lease(connection, owner_id)

    def release_lease(self, owner_id):
        """owner_id 为租约持有者；释放并返回结果。"""
        with self._lock, self.database.session() as connection:
            return stateService.release_lease(connection, owner_id)

    def snapshot(self):
        """无参数；返回状态快照，供控制台只读展示。"""
        with self._lock, self.database.session() as connection:
            return stateService.snapshot(connection)
