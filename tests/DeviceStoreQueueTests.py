"""功能：验证终端指令队列的过期清理与交互优先级。
实现：使用临时 SQLite 设备库，不连接真实设备；覆盖主动采样洪峰下的控制指令取件。
注册参数：无；测试仅依赖 D:/py39 标准 unittest 与终端 DeviceStore。
"""
import json
import tempfile
import time
import unittest
from pathlib import Path

from terminalService.fleetService.DeviceStore import DeviceStore


class DeviceStoreQueueTests(unittest.TestCase):
    """验证过期任务不会阻塞交互控制任务。"""

    def test_interactive_priority_and_expired_cleanup(self):
        """在主动采样任务之前返回 probe，并将过期任务写入终态。"""
        root = Path(tempfile.mkdtemp())
        store = DeviceStore(root / "devices.sqlite")
        try:
            now = time.time()
            rows = [
                ("a" * 32, {"id": "a" * 32, "type": "camera.presence", "expiresAt": now + 300}, now),
                ("b" * 32, {"id": "b" * 32, "type": "device.probe", "expiresAt": now + 300}, now + 1),
                ("c" * 32, {"id": "c" * 32, "type": "shell.exec", "expiresAt": now - 1}, now - 2),
            ]
            for key, body, created in rows:
                store.command_db.execute(
                    "INSERT INTO commands(id,deviceId,body,state,result,created,owner) "
                    "VALUES(?,?,?,'queued',NULL,?,NULL)",
                    (key, "phone", json.dumps(body), created),
                )
            pending = store._pending_commands("phone", "boot", now)
            self.assertEqual([item["type"] for item in pending], ["device.probe", "camera.presence"])
            expired = store.command_db.execute(
                "SELECT state,result FROM commands WHERE id=?", ("c" * 32,)
            ).fetchone()
            self.assertEqual(expired["state"], "done")
            self.assertIn("过期", expired["result"])
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
