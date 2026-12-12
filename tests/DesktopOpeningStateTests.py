"""功能：验证开屏轮换状态由 Facts 持久保存。
实现：临时目录覆盖会话重启、托盘短暂恢复和损坏状态；不启动桌面窗口。
注册参数：无。
"""
import tempfile
import threading
import time
import unittest
import json
from pathlib import Path

from facts.DesktopOpeningState import DesktopOpeningState
from facts.FactsService import FactsService
from kernel.transport.HttpJson import JsonHttpClient
from tools.MigrateDesktopOpeningState import MigrateDesktopOpeningState


class DesktopOpeningStateTests(unittest.TestCase):
    """检查开屏视频顺序和窗口离开时间不会因重复事件失真。"""

    def test_window_lifecycle_and_process_restart(self):
        """无参数；首次播放、短暂恢复不播放，进程重启继续下一段视频。"""
        with tempfile.TemporaryDirectory() as folder:
            state = DesktopOpeningState(folder)
            first = state.open("first", now=100000)
            self.assertEqual(first["source"], "/assets/Opening.mp4")
            self.assertEqual(state.open("first", now=200000), first)
            self.assertTrue(state.inactive("first", now=200000)["changed"])
            self.assertFalse(state.inactive("first", now=300000)["changed"])
            self.assertFalse(state.open("first", now=250000)["play"])
            state.inactive("first", now=260000)
            second = DesktopOpeningState(folder).open("second", now=270000)
            self.assertEqual(second["source"], "/assets/Opening2.mp4")

    def test_corrupt_state_rejects_without_replacement(self):
        """无参数；损坏的 Facts 状态保留原字节，避免重置轮换掩盖故障。"""
        with tempfile.TemporaryDirectory() as folder:
            state = DesktopOpeningState(folder)
            state.path.parent.mkdir(parents=True)
            state.path.write_text('{"next":99}', encoding="utf-8")
            original = state.path.read_bytes()
            with self.assertRaisesRegex(ValueError, "开屏状态文件无效"):
                state.open("fixture", now=100)
            self.assertEqual(state.path.read_bytes(), original)

    def test_legacy_migration_and_local_http(self):
        """无参数；旧 Electron 状态一次迁入 Facts，真实 HTTP 保持轮换并拒绝跨站写入。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            legacy = root / "OpeningPlaybackState.json"
            legacy.write_text(json.dumps({"next": 2, "shownAt": 100, "inactiveAt": 200}), encoding="utf-8")
            migrated = MigrateDesktopOpeningState(root, legacy).migrate()
            self.assertTrue(migrated["migrated"])
            self.assertFalse(MigrateDesktopOpeningState(root, legacy).migrate()["migrated"])
            service = FactsService(root, port=0)
            worker = threading.Thread(target=service.serve_forever, daemon=True)
            worker.start()
            try:
                for _ in range(100):
                    if service.server is not None:
                        break
                    time.sleep(.01)
                self.assertIsNotNone(service.server)
                client = JsonHttpClient(f"http://127.0.0.1:{service.server.server_port}")
                path = "/v1/facts/desktop-opening"
                status, _ = client.request_response("POST", path,
                    b'{"action":"open","session":"fixture"}',
                    headers={"Origin": "https://example.test"}, accept_errors=True)
                self.assertEqual(status, 403)
                result = client.request_json("POST", path, {"action": "open", "session": "fixture"})
                self.assertEqual(result["value"]["source"], "/assets/Opening3.mp4")
                self.assertEqual(client.request_json("POST", path,
                    {"action": "open", "session": "fixture"})["value"], result["value"])
            finally:
                if service.server is not None:
                    service.server.shutdown()
                    service.server.server_close()
                worker.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
