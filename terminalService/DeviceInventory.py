"""功能：设备清单库的只读仓储——设备身份、平台、能力与启用状态。

实现：只读打开 devices.sqlite，返回字典；不写库、不缓存；在线与租约判定在 DeviceState。
注册参数：database 为 kernel.storage.SqlDatabase（只读）；默认表名 devices。
"""


class DeviceInventory:
    """设备清单的唯一读取入口；终端服务写，事实服务与插件只经接口读。"""

    def __init__(self, database):
        """database 为只读 SqlDatabase 实例。"""
        self.database = database

    def list(self):
        """无参数；返回全部设备（含 id/name/kind/platform/transport/parentId/capabilities/enabled）。"""
        sql = ("SELECT id, name, kind, platform, transport, parentId, capabilities, enabled "
               "FROM devices ORDER BY id")
        return self._rows(sql)

    def get(self, device_id):
        """device_id 为设备标识；返回单条设备，不存在返回 None。"""
        rows = self._rows("SELECT id, name, kind, platform, transport, parentId, capabilities, "
                          "enabled FROM devices WHERE id=?", (device_id,))
        return rows[0] if rows else None

    def capabilities(self, device_id):
        """device_id 为设备标识；返回能力名列表（缺失返回空列表）。"""
        device = self.get(device_id)
        if not device:
            return []
        try:
            import json
            return list(json.loads(device.get("capabilities") or "[]"))
        except Exception:  # noqa: BLE001
            return []

    def enabled_devices(self):
        """无参数；返回启用的设备列表。"""
        return [row for row in self.list() if row.get("enabled")]

    def _rows(self, sql, params=()):
        """sql/params 为查询；返回字典列表，计数类字段转 int。"""
        with self.database.snapshot() as connection:
            cursor = connection.execute(sql, params)
            columns = [item[0] for item in cursor.description or []]
            rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
        for row in rows:
            row["enabled"] = bool(row.get("enabled"))
        return rows
