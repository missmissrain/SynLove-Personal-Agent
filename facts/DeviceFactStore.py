"""功能：持久化终端在线事实快照。

实现：使用 kernel.storage.SqlDatabase 保存一份有界 JSON 快照，Facts 服务只从本仓储读取状态。
注册参数：path 为 Facts 自有数据库路径，默认由启动脚本传入 runtime/facts/devices.sqlite。
"""

import json
import time
from kernel.storage.SqlDatabase import SqlDatabase


class DeviceFactStore:
    """Facts 服务的终端在线结论仓储。"""

    MAX_AGE_SECONDS = 15

    def __init__(self, path):
        """path 为 Facts 所有的状态库文件。"""
        self.db = SqlDatabase(path)
        self.db.migrate(["CREATE TABLE IF NOT EXISTS device_facts(id INTEGER PRIMARY KEY CHECK(id=1),payload TEXT NOT NULL)"])

    def replace(self, value):
        """value 为终端管理接口返回的完整快照，校验后原子替换并返回快照。"""
        if not isinstance(value, dict) or not isinstance(value.get("devices"), list):
            raise ValueError("终端事实快照格式无效")
        value = {**value, "checkedAt": time.time()}
        payload = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        with self.db.session() as connection:
            connection.execute("INSERT INTO device_facts(id,payload) VALUES(1,?) "
                               "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload", (payload,))
        return value

    def read(self):
        """无参数；返回新鲜快照，缺失或过期时报告终端状态未知。"""
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT payload FROM device_facts WHERE id=1").fetchone()
        value = json.loads(row[0]) if row else {}
        checked = value.get("checkedAt")
        if type(checked) not in (int, float) or not 0 <= time.time() - checked < self.MAX_AGE_SECONDS:
            raise TimeoutError("终端事实快照不可用")
        return value
