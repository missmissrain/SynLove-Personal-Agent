"""功能：离线核对屏幕观察静默门槛、路由、预算、去重与视觉模型协议。

注册参数无；使用临时配置、假设备、回环管理接口和假模型。
"""
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import Mock, patch
from screenInitiative.screenInitiative import ScreenInitiative
from screenInitiative.screenModel import ScreenModel
from screenInitiative.screenPolicy import ScreenPolicy
from screenInitiative.screenTerminal import ScreenTerminal
from presenceState.DeviceStateProbe import DeviceStateProbe

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "terminal-pc"))


class ScreenInitiativeTests(unittest.TestCase):
    """验证用户状态变化能够阻止错误打扰，模型不能突破投递规则。"""

    def test_observation_and_probe_share_terminal_http(self):
        """无参数；通过回环 HTTP 验证两条真实调用链各派单一次，并按原 ID 获取回执。"""
        from terminalConnection.client.TerminalApiClient import TerminalApiClient
        posted = []

        class Handler(BaseHTTPRequestHandler):
            """只接收测试命令并按原指令 ID 返回结果。"""

            def do_POST(self):
                """无参数；登记命令并返回原 ID。"""
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                posted.append(body)
                self.reply({"id": body["command"].get("id", "fixture")})

            def do_GET(self):
                """无参数；仅返回已提交命令的测试回执。"""
                key = posted[-1]["command"].get("id", "fixture")
                self.reply({"state": "done", "result": {"ok": self.path == "/v1/commands/" + key}})

            def reply(self, value):
                """value 为 JSON 响应字段；由回环管理接口返回。"""
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"ok": True, **value}).encode())

        with tempfile.TemporaryDirectory() as folder, HTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                client = TerminalApiClient({"adminURL": f"http://127.0.0.1:{server.server_port}",
                                            "adminToken": "fixture"})
                terminal = ScreenTerminal(Path(folder), {"terminalRoot": ".", "devices": ["pc"]},
                                          client=client)
                with patch("screenInitiative.screenTerminal.facts_client") as facts:
                    facts.return_value.devices.return_value = {"devices": [{"id": "pc", "online": True}]}
                    self.assertEqual(terminal.list_devices(), [{"id": "pc", "online": True}])
                    facts.return_value.devices.assert_called_once_with()
                self.assertTrue(terminal.observe_device("pc", {"action": "status"})["ok"])
                self.assertTrue(DeviceStateProbe(terminal).sample("pc", "device.probe", time.time())["ok"])
                with self.assertRaises(ValueError):
                    terminal.observe_audio("other")
            finally:
                server.shutdown()
                worker.join()
        self.assertEqual([row["deviceId"] for row in posted], ["pc", "pc"])
        self.assertEqual([(row["command"]["type"], row["command"]["params"]) for row in posted],
                         [("screen_observe", {"action": "status"}), ("device.probe", {})])

    def setUp(self):
        """无参数；事实接口与模型配置只使用测试替身，禁止访问运行服务与生产凭据。"""
        facts = patch("screenInitiative.screenInitiative.facts_client")
        self.facts = facts.start().return_value
        self.addCleanup(facts.stop)
        self.facts.presence.return_value = {}
        paths = patch("screenInitiative.screenModel.model_config",
                      side_effect=lambda root, name: Path(root) / "config" / name)
        paths.start()
        self.addCleanup(paths.stop)
        graph = patch('profilePresence.GraphProfileAdapter.GraphProfileAdapter._default_snapshot',
                      return_value={'nodes': [], 'edges': []})
        graph.start()
        self.addCleanup(graph.stop)

    def make_config(self):
        """无参数；返回非安静时段的测试配置，不影响生产设置。"""
        return {"enabled": True, "devices": ["pc"], "sampleSeconds": 90,
                "maxModelCallsPerHour": 8, "maxChatsPerDay": 6,
                "minChatIntervalSeconds": 1800, "speechExpiresSeconds": 90,
                "quietHours": ["00:00", "00:01"], "utcOffsetMinutes": 0,
                "voiceOutputs": {"pc": "pc"}, "allowSpeaker": {"pc": True}}

    def make_decision(self):
        """无参数；返回可被策略进一步否决的模拟建议。"""
        return {"speak": True, "busy": False, "sensitive": False, "confidence": 0.95,
                "text": "需要我帮你看一下这个问题吗？", "topicKey": "specificIssue",
                "emotion": "gentle", "modality": "auto"}

    def test_route_requires_fresh_unlocked_unambiguous_evidence(self):
        """新鲜活动和授权输出可选TTS；多设备、未知输出或文字建议改QQ，锁屏与敏感静默。"""
        now = 1795258800.0
        state = {"sampledAt": now, "idleSeconds": 1, "locked": False}
        devices = [{"id": "pc", "online": True, "capabilities": ["audio.playback"]}]
        cfg, decision = self.make_config(), self.make_decision()
        policy = ScreenPolicy(cfg)
        self.assertEqual(policy.choose_route(decision, "pc", {"pc": state}, devices, now)["mode"], "tts")
        self.assertEqual(policy.choose_route(decision, "pc", {"pc": state, "other": state},
                                            devices, now)["mode"], "qq")
        self.assertEqual(policy.choose_route(decision, "pc", {"pc": state}, devices, now + 31)["mode"], "silent")
        cfg["allowSpeaker"] = {}
        self.assertEqual(policy.choose_route(decision, "pc", {"pc": state}, devices, now)["mode"], "qq")
        decision["sensitive"] = True
        self.assertEqual(policy.choose_route(decision, "pc", {"pc": state}, devices, now)["mode"], "silent")

    def test_cooldown_and_restart_preserve_delivery_budget(self):
        """完成一次文字入队后，下一轮及新建实例均不得立即重复打扰。"""
        with tempfile.TemporaryDirectory() as folder:
            cfg = self.make_config()
            cfg["preferredChannel"] = "qq"
            terminal, model = Mock(), Mock()
            terminal.list_devices.return_value = [{"id": "pc", "online": True,
                                                    "capabilities": ["screen.observe"]}]
            terminal.observe_device.side_effect = lambda *args: {
                "sampledAt": time.time(), "idleSeconds": 1, "locked": False}
            terminal.read_frame.return_value = (b"fakeImage", {})
            model.decide_screen.return_value = self.make_decision()
            worker = ScreenInitiative(folder, Mock(), terminal, model)
            worker.primary_idle = lambda: True
            worker.tick_once(cfg)
            worker.deliver.assert_called_once()
            worker.tick_once(cfg)
            restarted = ScreenInitiative(folder, Mock(), terminal, model)
            restarted.primary_idle = lambda: True
            restarted.tick_once(cfg)
            restarted.deliver.assert_not_called()
            self.assertNotIn("fakeImage", worker.state_path.read_text("utf-8"))
            self.assertNotIn("需要我", worker.state_path.read_text("utf-8"))

    def test_silent_and_dry_run_never_deliver(self):
        """模型不想开口或验收模式均不调用合成、文字入队或播放器。"""
        with tempfile.TemporaryDirectory() as folder:
            cfg = self.make_config()
            cfg["dryRun"] = True
            terminal, model, pipe = Mock(), Mock(), Mock()
            terminal.list_devices.return_value = [{"id": "pc", "online": True,
                                                    "capabilities": ["screen.observe", "audio.playback"]}]
            terminal.observe_device.side_effect = lambda *args: {
                "sampledAt": time.time(), "idleSeconds": 1, "locked": False}
            terminal.read_frame.return_value = (b"fakeImage", {})
            model.decide_screen.return_value = self.make_decision()
            worker = ScreenInitiative(folder, pipe, terminal, model)
            worker.primary_idle = lambda: True
            worker.tick_once(cfg)
            terminal.queue_text.assert_not_called()
            terminal.play_audio.assert_not_called()
            pipe.process_reply.assert_not_called()

    def test_stop_during_model_call_prevents_late_delivery(self):
        """停止请求发生在模型判断期间，返回的建议不能再占用开口预算或发送消息。"""
        with tempfile.TemporaryDirectory() as folder:
            terminal, model, deliver = Mock(), Mock(), Mock()
            terminal.list_devices.return_value = [{'id': 'pc', 'online': True,
                                                    'capabilities': ['screen.observe']}]
            terminal.observe_device.side_effect = lambda *_args: {
                'sampledAt': time.time(), 'idleSeconds': 1, 'locked': False}
            terminal.read_frame.return_value = b'fakeImage', {}
            worker = ScreenInitiative(folder, deliver, terminal, model)
            worker.primary_idle = lambda: True

            def decide(*_args):
                """_args为观察请求；模拟模型返回前收到了退出通知。"""
                worker.stop.set()
                return self.make_decision()

            model.decide_screen.side_effect = decide
            worker.tick_once(self.make_config())
            model.decide_screen.assert_called_once()
            deliver.assert_not_called()
            self.assertEqual(worker.state['chats'], 0)

    def test_model_sends_reference_image_via_responses_without_tools(self):
        """主模型收到真实图片类型，输出非法字段被拒绝，不允许模型提供收件人或工具。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config").mkdir()
            (root / "prompts").mkdir()
            (root / "prompts/ScreenInitiative.md").write_text("测试提示词", "utf-8")
            (root / "config/modelConfig.json").write_text(json.dumps({
                "defaultModel": {"provider": "test", "model": "vision"},
                "providers": {"test": {"api": "openai-responses", "baseURL": "https://example.invalid/v1"}},
            }), "utf-8")
            (root / "config/secrets.json").write_text(json.dumps({
                "providers": {"test": {"apiKey": "fakeOfflineCredential"}}}), "utf-8")
            call = Mock(return_value={"output": [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps(self.make_decision())}]}]})
            model = ScreenModel(root, call)
            self.assertTrue(model.decide_screen(b"jpeg", {})["speak"])
            payload = call.call_args.args[1]
            self.assertEqual(payload["input"][0]["content"][1]["type"], "input_image")
            self.assertFalse(payload["store"])
            self.assertNotIn("tools", payload)
            with self.assertRaises(ValueError):
                model.validate_decision({**self.make_decision(), "confidence": float("nan")})
            # 失败后的回退也受真实请求预算限制，不能在一轮内突破额度。
            config = json.loads((root / "config/modelConfig.json").read_text("utf-8"))
            config["failover"] = {"enabled": True, "order": [{"provider": "test", "model": "fallback"}]}
            (root / "config/modelConfig.json").write_text(json.dumps(config), "utf-8")
            call.reset_mock()
            call.side_effect = OSError("fakeFailure")
            attempts = iter((True, False))
            model.before_request = lambda: next(attempts)
            with self.assertRaises(RuntimeError):
                model.decide_screen(b"jpeg", {})
            self.assertEqual(call.call_count, 1)


if __name__ == "__main__":
    unittest.main()
