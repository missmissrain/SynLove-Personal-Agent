"""功能：设备状态仓储——在线判定、租约与最近心跳，供事实服务查询。

实现：只读打开设备库，按 lastSeen 与 leaseUntil 计算在线；写操作仍归终端与中继服务。
注册参数：database 为只读 SqlDatabase；默认在线窗口 90 秒（与终端心跳租约一致）。
"""

import time


class DeviceState:
    """设备在线与租约的唯一读取入口；只读，不写库。"""

    def __init__(self, database, online_window=90):
        """database 为只读 SqlDatabase；online_window 为心跳失效秒数。"""
        self.database = database
        self.online_window = int(online_window)

    def snapshot(self, now=None):
        """now 为可选时间戳；返回 {deviceId: {online, lastSeen, leaseUntil}}。"""
        moment = float(now if now is not None else time.time())
        with self.database.snapshot() as connection:
            cursor = connection.execute("SELECT id, lastSeen, leaseUntil FROM devices")
            rows = cursor.fetchall()
        result = {}
        for device_id, last_seen, lease_until in rows:
            last_seen = float(last_seen or 0)
            lease_until = float(lease_until or 0)
            online = max(last_seen, lease_until) >= moment - self.online_window
            result[str(device_id)] = {"online": online, "lastSeen": last_seen,
                                      "leaseUntil": lease_until}
        return result

    def online_ids(self, now=None):
        """now 为可选时间戳；返回在线设备 ID 集合。"""
        return {device_id for device_id, row in self.snapshot(now).items() if row["online"]}

    def is_online(self, device_id, now=None):
        """device_id 为设备标识；返回是否在线。"""
        return bool(self.snapshot(now).get(str(device_id), {}).get("online"))
