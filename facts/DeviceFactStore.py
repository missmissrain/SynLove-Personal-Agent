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
        """value 为原始设备观测和心跳窗口；校验后原子替换快照。"""
        if (not isinstance(value, dict) or not isinstance(value.get("devices"), list)
                or type(value.get("offlineSeconds")) is not int or value["offlineSeconds"] <= 0):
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
        now = time.time()
        checked = value.get("checkedAt")
        if ("offlineSeconds" not in value or type(checked) not in (int, float)
                or not 0 <= now - checked < self.MAX_AGE_SECONDS):
            raise TimeoutError("终端事实快照不可用")
        devices = []
        for row in value["devices"]:
            enabled, paired = bool(row["enabled"]), row["identityReady"]
            seen = row["lastSeen"] or 0
            online = (enabled and paired and row["adapterSupported"]
                      and seen > 0 and 0 <= now - seen < value["offlineSeconds"])
            status = ("disabled" if not enabled else "reserved" if not paired else
                      "online" if online else "offline")
            lease = row.get("leaseUntil")
            active = None if lease is None else bool(enabled and paired and lease > now)
            devices.append({**row, "enabled": enabled, "online": bool(online), "status": status,
                            "leaseActive": active})
        return {"checkedAt": checked, "devices": devices}
