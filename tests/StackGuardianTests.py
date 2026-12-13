"""功能：验证 Facts 整栈守护的阈值、暂停、恢复和失败回滚。
实现：使用临时项目根、假时钟与假进程管理器，不启停真实服务。
注册参数：标准 unittest 自动发现，无外部配置。
"""
import tempfile
import json
import http.client
import threading
import time
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend-service"))
from facts.StackGuardian import StackGuardian
from facts.FactsService import FactsService
from facts.FactsClient import FactsClient


class StackGuardianTests(unittest.TestCase):
    """验证整栈守护只在满足条件后派发，以及管理失败后状态不变。"""

    def setUp(self):
        """无参数；准备临时脚本和受控目录、进程与探针。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "tools").mkdir()
        for name in ("start_stack.py", "tools/RestartStack.py", "tools/stop_stack.py"):
            (self.root / name).write_text("", encoding="utf-8")
        self.now = 1_800_000_000_000
        catalog = Mock()
        catalog.get_service.side_effect = lambda name: {
            "core": {"webURL": "http://127.0.0.1:3080"},
            "channels": {"weixinAdminURL": "http://127.0.0.1:3081"}}[name]
        self.manager = Mock()
        self.manager.spawn.return_value = SimpleNamespace(pid=1234)
        self.probe = Mock(return_value=(False, "离线"))
        self.guardian = StackGuardian(self.root, catalog=catalog, manager=self.manager,
                                      probe=self.probe, clock=lambda: self.now)

    def test_threshold_and_pause(self):
        """无参数；连续三次失败才启动，手动停止和重启均遵守暂停标记。"""
        self.guardian.check_once()
        self.guardian.check_once()
        self.assertEqual(self.manager.spawn.call_count, 0)
        self.guardian.check_once()
        self.assertEqual(self.manager.spawn.call_count, 1)
        self.guardian.control("stop")
        self.assertTrue(self.guardian.snapshot()["paused"])
        self.assertTrue(self.guardian.pause_path.is_file())
        self.guardian.resume()
        self.assertFalse(self.guardian.snapshot()["paused"])
        self.assertFalse(self.guardian.pause_path.exists())

    def test_quit_routes_full_shutdown_through_facts(self):
        """无参数；完整退出由 Facts 派发含业务服务的停栈，并长时间保持暂停。"""
        result = self.guardian.control("quit")
        self.assertTrue(result["ok"])
        self.assertEqual(result["pid"], 1234)
        spec = self.manager.spawn.call_args.args[0]
        self.assertEqual(spec.command[-3:], ["--pause-seconds", "315360000", "--with-business"])
        self.assertTrue(self.guardian.snapshot()["paused"])
        self.assertTrue(self.guardian.pause_path.is_file())

    def test_spawn_failure_restores_previous_pause(self):
        """无参数；派发失败不得清除用户原有暂停，也不得虚报已提交。"""
        self.guardian.pause("原有停机", 3600000)
        original = self.guardian.pause_path.read_bytes()
        self.manager.spawn.side_effect = OSError("无法启动")
        with self.assertRaises(OSError):
            self.guardian.control("start")
        self.assertEqual(self.guardian.pause_path.read_bytes(), original)
        self.assertEqual(self.guardian.snapshot()["paused_reason"], "原有停机")
        self.assertEqual(self.guardian.last_start_request_at, 0)

    def test_semantic_recovery_shares_pause_and_cooldown(self):
        """无参数；语义故障与自动恢复共用冷却和暂停，重复请求不重复起栈。"""
        first = self.guardian.control("recover", "QQ 网关掉线")
        self.assertTrue(first["ok"])
        self.assertFalse(self.guardian.control("recover", "QQ 网关掉线")["ok"])
        self.assertEqual(self.manager.spawn.call_count, 1)
        self.now += 600001
        self.guardian.pause("手动停止", 3600000)
        self.assertFalse(self.guardian.control("recover", "Gemma 不可用")["ok"])
        self.guardian.resume()
        self.assertTrue(self.guardian.control("recover", "Gemma 不可用")["ok"])
        self.assertEqual(self.manager.spawn.call_count, 2)

    def test_guard_requests_facts_recovery(self):
        """无参数；链路巡检只向 Facts 提交恢复，不保留本地启动入口。"""
        from tools import guardService
        with patch.object(guardService, "FactsClient") as client, patch.object(guardService, "log"):
            client.return_value.request_stack_recovery.return_value = {"ok": True, "note": "已提交"}
            guardService.restart_stack("QQ 网关掉线")
            client.assert_called_once_with(root=guardService.ROOT)
            client.return_value.request_stack_recovery.assert_called_once_with("QQ 网关掉线")

    def test_guard_reads_facts_pause_and_fails_closed(self):
        """无参数；链路巡检只采用 Facts 暂停结论，服务失联时停止本轮恢复。"""
        from tools import guardService
        with patch.object(guardService, "FactsClient") as client, patch.object(guardService, "log"):
            client.return_value.stack_status.return_value = {"paused": False}
            self.assertFalse(guardService._halt_marker_active())
            client.return_value.stack_status.return_value = {"paused": True}
            self.assertTrue(guardService._halt_marker_active())
            client.return_value.stack_status.side_effect = RuntimeError("offline")
            self.assertTrue(guardService._halt_marker_active())

    def test_facts_http_rejects_browser_origin(self):
        """无参数；真实 Facts HTTP 守护路由可读写，并拒绝浏览器跨源调用。"""
        service = FactsService(self.root, port=0)
        service.stack_guardian = self.guardian
        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        for _ in range(50):
            if service.server is not None:
                break
            time.sleep(0.02)
        self.assertIsNotNone(service.server)
        port = service.server.server_address[1]
        self.addCleanup(service.server.server_close)
        self.addCleanup(service.server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        conn.request("GET", "/v1/facts/stack")
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertIn("config", json.loads(response.read()))
        conn.request("POST", "/v1/facts/stack/config", body=json.dumps({"fail_threshold": 4}),
                     headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read())["config"]["fail_threshold"], 4)
        conn.request("POST", "/v1/facts/stack/control", body='{"action":"stop"}',
                     headers={"Origin": "http://malicious.invalid"})
        response = conn.getresponse()
        self.assertEqual(response.status, 403)
        response.read()
        self.assertEqual(self.manager.spawn.call_count, 0)
        conn.close()
        client = FactsClient(base_url="http://127.0.0.1:%d/v1" % port)
        self.assertFalse(client.stack_status()["paused"])
        original = client.startup_state("snapshot")["revision"]
        self.assertFalse(client.startup_state("check", original)["stopped"])
        self.guardian.pause("启动期间的新停止", 60000)
        self.assertTrue(client.startup_state("check", original)["stopped"])
        self.assertFalse(client.startup_state("complete", original)["completed"])
        self.assertTrue(client.stack_status()["paused"])
        old = client.startup_state("snapshot")["revision"]
        self.assertTrue(client.startup_state("complete", old)["completed"])
        self.assertFalse(client.stack_status()["paused"])
        result = client.request_stack_recovery("QQ 网关掉线")
        self.assertTrue(result["ok"])
        self.assertEqual(self.manager.spawn.call_count, 1)


if __name__ == "__main__":
    unittest.main()
