"""功能：验证主动统一服务的提醒/iteration 组合与 HTTP 状态契约。
实现：注入轻量调度器，不启动真实提醒、任务进程或外部通道。
注册参数：无。
"""
import json
import unittest
import threading
import time
import socket
import http.client
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from kernel.transport.HttpJson import JsonHttpClient

from proactive.ProactiveService import ProactiveService


class ProactiveServiceTests(unittest.TestCase):
    """验证主动服务只保留一个调度入口。"""

    def test_run_once_combines_reminder_and_iteration(self):
        """一次 tick 同时调用提醒和 iteration，并返回两者状态。"""
        reminder = Mock()
        reminder.run_once.return_value = 2
        iteration = Mock()
        iteration.status.return_value = {"jobs": []}
        with TemporaryDirectory() as root:
            service = ProactiveService(Path(root), host="127.0.0.1", port=0,
                                       plugins=reminder, iteration=iteration)
            result = service.run_once()
        self.assertEqual(result["plugins"], 2)
        self.assertEqual(result["iteration"], {"jobs": []})
        reminder.run_once.assert_called_once_with()
        iteration._tick.assert_called_once()

    def test_status_without_iteration_is_explicit(self):
        """没有 iteration 配置时返回明确 null，不伪造任务状态。"""
        reminder = Mock()
        with TemporaryDirectory() as root:
            service = ProactiveService(Path(root), host="127.0.0.1", port=0, plugins=reminder)
            status = service.status()
        self.assertEqual(status["service"], "proactive")
        self.assertIsNone(status["iteration"])

    def test_manual_tick_cannot_overlap_background_tick(self):
        """并发手动与后台 tick 必须串行，避免重复领取计划或并发推进 iteration。"""
        started = threading.Event()
        release = threading.Event()
        active = 0
        peak = 0
        calls = 0
        lock = threading.Lock()

        def tick():
            nonlocal active, peak, calls
            calls += 1
            with lock:
                active += 1
                peak = max(peak, active)
            started.set()
            release.wait(2)
            with lock:
                active -= 1
            return {}

        reminder = Mock(run_once=tick)
        with TemporaryDirectory() as root:
            service = ProactiveService(Path(root), host="127.0.0.1", port=0, plugins=reminder)
            first = threading.Thread(target=service.run_once)
            second = threading.Thread(target=service.run_once)
            first.start()
            self.assertTrue(started.wait(1))
            second.start()
            time.sleep(.05)
            self.assertEqual(peak, 1)
            release.set()
            first.join(2)
            second.join(2)
        self.assertEqual(peak, 1)
        self.assertEqual(calls, 2)

    def test_background_tick_failure_is_visible_in_status(self):
        """后台 tick 失败后继续存活，并向状态接口暴露错误类型。"""
        reminder = Mock()
        reminder.run_once.side_effect = ValueError("fixture")
        with TemporaryDirectory() as root:
            service = ProactiveService(Path(root), host="127.0.0.1", port=0, plugins=reminder)
            service.stop_event.set()
            service.stop_event.clear()
            thread = threading.Thread(target=service._loop, daemon=True)
            thread.start()
            deadline = time.monotonic() + 1
            while service.last_error is None and time.monotonic() < deadline:
                time.sleep(.01)
            service.stop_event.set()
            thread.join(2)
            self.assertEqual(service.last_error["type"], "ValueError")
            self.assertEqual(service.status()["lastError"]["type"], "ValueError")

    def test_manual_tick_returns_503_on_scheduler_failure(self):
        """手动 HTTP tick 失败时返回明确 503，不让请求线程断开。"""
        reminder = Mock()
        reminder.run_once.side_effect = RuntimeError("fixture")
        with TemporaryDirectory() as root:
            service = ProactiveService(root, "127.0.0.1", 0, plugins=reminder,
                                       presence=Mock(), activation=Mock())
            thread = threading.Thread(target=service.serve_forever, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 3
                while service.server is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(service.server)
                status, body = JsonHttpClient(
                    "http://127.0.0.1:%d" % service.server.server_port
                ).request_response("POST", "/v1/tick", b"", accept_errors=True)
                self.assertEqual(status, 503)
                self.assertEqual(json.loads(body)["errorType"], "RuntimeError")
            finally:
                service.stop()
                thread.join(3)

    def test_research_state_http_uses_owned_repository(self):
        """HTTP 状态动作确实读写主动服务仓储并保持卡片与预算协议。"""
        with TemporaryDirectory() as root, patch.dict("os.environ", {"DSH_HOME": root}):
            service = ProactiveService(root, "127.0.0.1", 0, plugins=Mock(run_once=Mock(return_value={})),
                                       presence=Mock(), activation=Mock())
            service.research = Mock()
            thread = threading.Thread(target=service.serve_forever, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 3
                while service.server is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(service.server)
                client = JsonHttpClient("http://127.0.0.1:%d" % service.server.server_port)
                saved = client.request_json("POST", "/v1/research/state", {
                    "operation": "set_state", "params": {"patch": {"next_research_at": 123456}}
                })
                read = client.request_json("POST", "/v1/research/state", {
                    "operation": "state", "params": {}
                })
                self.assertTrue(saved["ok"])
                self.assertEqual(read["value"]["next_research_at"], 123456)
                self.assertEqual(service.research_state.state()["next_research_at"], 123456)
            finally:
                service.stop()
                thread.join(3)

    def test_catalog_controls_endpoint_and_invalid_config_is_not_hidden(self):
        """显式覆盖与目录默认均生效，损坏目录不回落到另一端口。"""
        registry = Mock()
        registry.get_service.return_value = {"host": "127.0.0.1", "port": 32123}
        with TemporaryDirectory() as root:
            service = ProactiveService(root, plugins=Mock(run_once=Mock(return_value={})), registry=registry)
            self.assertEqual((service.host, service.port), ("127.0.0.1", 32123))
            registry.get_service.side_effect = ValueError("配置无效")
            with self.assertRaisesRegex(ValueError, "配置无效"):
                ProactiveService(root, plugins=Mock(run_once=Mock(return_value={})), registry=registry)

    def test_real_http_preserves_jobs_and_rejects_duplicate_scheduler(self):
        """随机端口验证旧任务接口、失败状态和同根目录独占，停止后可释放锁。"""
        with TemporaryDirectory() as root:
            reminder, iteration = Mock(), Mock()
            reminder.run_once.return_value = 0
            iteration.status.return_value = {"jobs": [{"name": "fixture"}]}
            iteration.registry.list.return_value = [{"name": "fixture"}]
            iteration.run.return_value = {"running": True}
            activation = Mock()
            activation.snapshot.return_value = {"chatsToday": 2}
            activation.fresh_route.return_value = {"target": "desktop"}
            presence = Mock()
            service = ProactiveService(root, "127.0.0.1", 0, plugins=reminder, iteration=iteration,
                                       activation=activation, presence=presence)
            fixture = Path(root)
            config = fixture / "skills/config/skillReview.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({"skillsDir": "fixtureSkills"}), encoding="utf-8")
            skill = fixture / "fixtureSkills/fixture/SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text("test", encoding="utf-8")
            (fixture / "runtime").mkdir(exist_ok=True)
            (fixture / "runtime/skill-review-state.json").write_text(json.dumps({
                "last_run_at": "2026-12-08 10:00:00", "last_saved": ["fixture"], "last_staged": [],
            }), encoding="utf-8")
            thread = threading.Thread(target=service.serve_forever, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while service.server is None and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(service.server)
                client = JsonHttpClient("http://127.0.0.1:%d" % service.server.server_port)
                self.assertEqual(client.request_json("GET", "/health")["service"], "proactive")
                from proactive.ProactiveClient import ProactiveClient
                control = ProactiveClient(config={"baseURL": client.base + "/v1", "timeoutSeconds": 3,
                                                   "management": "external"})
                self.assertEqual(control.activation(), {"chatsToday": 2})
                self.assertEqual(control.activation_route("source"), {"target": "desktop"})
                activation.fresh_route.assert_called_once_with("source")
                status, _ = client.request_response("POST", "/v1/activation/route", b'[]', accept_errors=True)
                self.assertEqual(status, 400)
                activity = client.request_json("GET", "/v1/status")["value"]["activities"]
                self.assertEqual([row["id"] for row in activity], ["skill-review", "skill-fixture"])
                self.assertIn("新增 1 项", activity[0]["text"])
                self.assertEqual(client.request_json("GET", "/v1/jobs")["jobs"], [{"name": "fixture"}])
                self.assertEqual(client.request_json("GET", "/v1/status")["value"]["jobs"],
                                 [{"name": "fixture"}])
                self.assertTrue(control.run_job("fixture")["running"])
                iteration.run.assert_called_once_with("fixture", wait=False)
                for error, code in ((KeyError("missing"), 404), (RuntimeError("running"), 409)):
                    iteration.run.side_effect = error
                    for _ in range(8):
                        status, _ = client.request_response("POST", "/v1/jobs/fixture/run", b' ' * 4096,
                                                            accept_errors=True)
                        self.assertEqual(status, code)
                started = threading.Event()

                def run_after_body(*_args, **_kwargs):
                    """模拟任务接收；只在完整正文到达后允许产生副作用。"""
                    started.set()
                    return {'running': True}

                iteration.run.side_effect = run_after_body
                with socket.create_connection(service.server.server_address, timeout=3) as connection:
                    connection.sendall(b'POST /v1/jobs/fixture/run HTTP/1.0\r\nContent-Length: 2\r\n\r\n')
                    self.assertFalse(started.wait(.05))
                    connection.sendall(b'{}')
                    response = http.client.HTTPResponse(connection)
                    response.begin()
                    self.assertEqual(response.status, 202)
                    response.read()
                    response.close()
                self.assertTrue(started.is_set())
                duplicate = ProactiveService(root, "127.0.0.1", 0, plugins=Mock(run_once=Mock(return_value={})), iteration=Mock())
                with self.assertRaisesRegex(RuntimeError, "另一个实例"):
                    duplicate.serve_forever()
                self.assertIsNone(duplicate.thread)
            finally:
                service.stop()
                thread.join(5)
            self.assertFalse(thread.is_alive())
            presence.start.assert_called_once_with()
            self.assertTrue(presence.stop.called)
            from kernel.process.ServiceLease import ServiceLease
            lease = ServiceLease(Path(root) / "runtime/proactive.lock").acquire()
            lease.close()

    def test_startup_reuses_service_and_respects_management(self):
        """启动编排复用统一服务、尊重disabled；离线才使用既有可运行脚本。"""
        from services.StartupServices import StartupServices
        registry = Mock()
        cfg = {"baseURL": "http://127.0.0.1:1/v1", "management": "managed"}
        registry.get_service.return_value = cfg
        with TemporaryDirectory() as root, patch("kernel.transport.HttpJson.JsonHttpClient.request_json") as health, \
                patch("services.StartupServices.ProcessManager.spawn") as spawn:
            startup = StartupServices(root)
            health.return_value = {"ok": True, "service": "proactive"}
            self.assertEqual(startup.start_proactive_service({}, registry)["state"], "already_running")
            spawn.assert_not_called()
            cfg["management"] = "disabled"
            self.assertEqual(startup.start_proactive_service({}, registry)["state"], "external_or_disabled")
            spawn.assert_not_called()
            cfg["management"] = "managed"
            health.side_effect = OSError("offline")
            startup.start_proactive_service({}, registry)
            spec = spawn.call_args.args[0]
            self.assertEqual(spec.command[2:4], ["-m", "proactive.ProactiveService"])

    def test_owner_starts_moved_activation_with_catalog_channel(self):
        """统一宿主实际装配迁移后的运行时，通道地址消费目录，不启动观察或模型。"""
        registry = Mock()
        registry.get_service.return_value = {"baseURL": "http://127.0.0.1:32124/v1"}
        with TemporaryDirectory() as root, patch("proactive.ActivationRuntime.ScreenInitiative.start_worker") as worker:
            service = ProactiveService(root, "127.0.0.1", 0, plugins=Mock(run_once=Mock(return_value={})),
                                       iteration=Mock(), registry=registry, presence=Mock())
            try:
                service.start()
                self.assertEqual(service.activation.message, "http://127.0.0.1:32124")
                self.assertIs(service.activation.routes, service.presence.routes)
                self.assertIs(service.activation.initiative.audio_router, service.presence.routes)
                worker.assert_called_once_with()
                self.assertEqual([call.args[0] for call in registry.get_service.call_args_list],
                                 ["channels", "plugins"])
            finally:
                service.stop()
                service.thread.join(3)


if __name__ == "__main__":
    unittest.main()
