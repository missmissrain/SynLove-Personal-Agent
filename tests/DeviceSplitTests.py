"""功能：设备清单与状态拆分的契约测试——清单只读、在线按租约判定。

注册参数：无；使用临时 sqlite 与真实表结构，不触碰生产设备库。
"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from kernel.storage.SqlDatabase import SqlDatabase
from terminalService.DeviceInventory import DeviceInventory
from terminalService.DeviceState import DeviceState

SCHEMA = """CREATE TABLE devices(id TEXT PRIMARY KEY,name TEXT,kind TEXT,platform TEXT,
transport TEXT,parentId TEXT,publicKey TEXT,enabled INTEGER,lastSeen REAL DEFAULT 0,
bootId TEXT,leaseUntil REAL DEFAULT 0,capabilities TEXT DEFAULT '[]',
settings TEXT DEFAULT '{}')"""


def _database():
    """返回指向临时设备库的只读 SqlDatabase 与路径。"""
    tmp = tempfile.TemporaryDirectory()
    path = Path(tmp.name) / "devices.sqlite"
    connection = sqlite3.connect(path)
    connection.execute(SCHEMA)
    connection.execute("INSERT INTO devices VALUES "
                       "('pc','天选','windows','Windows','direct','','k',1,1000, 'b', 2000, "
                       "'[\"shell.exec\",\"file.stream\"]','{}')")
    connection.execute("INSERT INTO devices VALUES "
                       "('phone','索尼','android','Android 13','direct','','k',0,500,'b',600,'[]','{}')")
    connection.commit()
    connection.close()
    return SqlDatabase(path, read_only=True), tmp, path


class DeviceSplitTests(unittest.TestCase):
    """清单与状态分属两个入口，互不写库。"""

    def test_inventory_lists_and_filters(self):
        database, tmp, _path = _database()
        self.addCleanup(tmp.cleanup)
        inventory = DeviceInventory(database)
        self.assertEqual([row["id"] for row in inventory.list()], ["pc", "phone"])
        self.assertEqual([row["id"] for row in inventory.enabled_devices()], ["pc"])
        self.assertEqual(inventory.capabilities("pc"), ["shell.exec", "file.stream"])
        self.assertEqual(inventory.capabilities("phone"), [])

    def test_state_uses_lease_window(self):
        database, tmp, _path = _database()
        self.addCleanup(tmp.cleanup)
        state = DeviceState(database, online_window=90)
        self.assertIn("pc", state.online_ids(now=2050))
        self.assertNotIn("phone", state.online_ids(now=2050))
        self.assertFalse(state.is_online("phone", now=2050))
        self.assertTrue(state.is_online("pc", now=2050))

    def test_state_goes_offline_after_window(self):
        database, tmp, _path = _database()
        self.addCleanup(tmp.cleanup)
        state = DeviceState(database, online_window=90)
        self.assertEqual(state.online_ids(now=5000), set())

    def test_unknown_device_is_not_online(self):
        database, tmp, _path = _database()
        self.addCleanup(tmp.cleanup)
        self.assertIsNone(DeviceInventory(database).get("nope"))
        self.assertFalse(DeviceState(database).is_online("nope"))


if __name__ == "__main__":
    unittest.main()
