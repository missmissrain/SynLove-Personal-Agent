"""执行设备路由回归：假设备状态验证天选优先、离线兜底与不明网络状态停止，不调用模型。"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from pluginService.plugins.coding.CodingJobRouter import CodingJobRouter


class CodexRoutingTests(unittest.TestCase):
    """避免网络抖动触发两端同时跑相同任务。"""

    def setUp(self):
        """无参数。替换 Facts 客户端，避免回归查询真实设备。"""
        fixture = patch("pluginService.plugins.coding.CodingJobRouter.facts_client")
        self.facts = fixture.start().return_value
        self.addCleanup(fixture.stop)

    def make_dispatcher(self, rows):
        """rows为假设备列表，不初始化真实管理器或读取任何凭据。"""
        service = CodingJobRouter.__new__(CodingJobRouter)
        service.settings = {}
        service.gateway = Mock()
        self.facts.devices.return_value = {"devices": rows}
        return service

    def test_online_primary(self):
        """首选在线且具备异步编码能力时，必须选天选。"""
        service = self.make_dispatcher([{"id": "tianxuanLaptop", "online": True, "capabilities": ["coding.run"]}])
        self.assertEqual(service.select_device(), "tianxuanLaptop")

    def test_offline_fallback(self):
        """确认天选离线后才使用服务器。"""
        service = self.make_dispatcher([{"id": "tianxuanLaptop", "online": False}])
        self.assertEqual(service.select_device(), "server")
        service.settings["fallbackLocal"] = False
        with self.assertRaises(RuntimeError):
            service.select_device()

    def test_unknown_network_does_not_fallback(self):
        """无参数。服务超时、缺少设备结论或能力不足时停止派单。"""
        service = self.make_dispatcher([])
        self.facts.devices.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            service.select_device()
        self.facts.devices.side_effect = None
        for rows in ([], [{"id": "tianxuanLaptop", "online": None}]):
            service = self.make_dispatcher(rows)
            with self.assertRaisesRegex(RuntimeError, "在线状态待确认"):
                service.select_device()
        service = self.make_dispatcher([{"id": "tianxuanLaptop", "online": True, "capabilities": []}])
        with self.assertRaises(RuntimeError):
            service.select_device()

    def test_retry_reuses_original_device_and_engine(self):
        """无参数；提交回执丢失后，配置改变也只查询或启动同一设备上的同一个任务。"""
        with tempfile.TemporaryDirectory() as root:
            service = CodingJobRouter(Path(root), {"engine": "opencode"})
            service.gateway = Mock()
            self.facts.devices.return_value = {"devices": [
                {"id": "tianxuanLaptop", "online": True, "capabilities": ["coding.opencode"]},
            ]}
            service.gateway.dispatch.return_value = {"pending": True, "requestId": "unknown"}
            started = service.start_task("测试任务")
            self.assertEqual(started["state"], "running")
            first = service.gateway.dispatch.call_args
            service.settings = {"engine": "codex", "primaryDevice": "server"}
            data = "测试完成".encode("utf-8")
            digest = hashlib.sha256(data).hexdigest()
            service.files = Mock()
            service.files.read_file.return_value = data
            service.gateway.dispatch.return_value = {"ok": True, "state": "done", "resultPath": "done.txt",
                                                      "resultBytes": len(data), "resultSha256": digest}
            resumed = service.start_task("测试任务")
            self.assertEqual(resumed["state"], "done")
            result = service.result_task(started["jobId"])
            self.facts.devices.assert_called_once_with()
            self.assertEqual(result["text"], "测试完成")
            calls = service.gateway.dispatch.call_args_list
            self.assertEqual(calls[0], first)
            self.assertEqual(calls[1].args[1], "opencode_job")
            self.assertEqual(calls[1].args[2], {"action": "status", "jobId": hashlib.sha256("测试任务".encode("utf-8")).hexdigest()[:32]})
            service.files.read_file.assert_called_once_with("tianxuanLaptop", "done.txt", len(data), digest)

    def test_local_fallback_uses_configured_engine(self):
        """无参数；本机兜底使用配置的 OpenCode，而非固定启动 Codex。"""
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            data = b"sealed"
            output = path / "result.txt"
            output.write_bytes(data)
            service = CodingJobRouter(path, {"engine": "opencode", "primaryDevice": "server"})
            service.gateway = Mock()
            service.files = Mock()
            service.files.read_file.return_value = data
            service.gateway.dispatch.return_value = {
                "ok": True, "state": "done", "resultPath": str(output), "resultBytes": len(data),
                "resultSha256": hashlib.sha256(data).hexdigest()}
            started = service.start_task("本机任务")
            self.assertEqual(service.result_task(started["jobId"])["text"], "sealed")
            self.assertEqual(service.gateway.dispatch.call_args.args[:2], ("server", "opencode_job"))

    def test_cancel_remote_keeps_receipt_route_and_rejects_failures(self):
        """取消沿用持久设备和引擎；失败、未确认及伪造 ID 不得改写回执或切到本机。"""
        with tempfile.TemporaryDirectory() as root:
            service = CodingJobRouter(Path(root), {"engine": "codex", "primaryDevice": "server"})
            service.gateway = Mock()
            key = "b" * 32
            path = service.home / (key + ".json")
            record = {"device": "fixture-device", "engine": "opencode", "jobId": key, "state": "running"}
            path.write_text(json.dumps(record), encoding="utf-8")
            before = path.read_bytes()
            service.gateway.dispatch.return_value = {"ok": True, "state": "cancelling"}
            result = service.cancel_task(key, "opencode")
            self.assertEqual(result["device"], "fixture-device")
            service.gateway.dispatch.assert_called_once_with("fixture-device", "opencode_job",
                {"action": "cancel", "jobId": key}, nested=True)
            for reply in ({"ok": False, "error": "拒绝"}, {"pending": True, "requestId": "wait"}):
                service.gateway.dispatch.return_value = reply
                with self.assertRaises(RuntimeError):
                    service.cancel_task(key, "opencode")
            service.gateway.dispatch.reset_mock()
            with self.assertRaises(ValueError):
                service.cancel_task(key, "codex")
            with self.assertRaises(ValueError):
                service.cancel_task("../invalid")
            with self.assertRaises(FileNotFoundError):
                service.cancel_task("c" * 32)
            service.gateway.dispatch.assert_not_called()
            self.assertEqual(path.read_bytes(), before)

    def test_remote_archive_upload_and_result_use_same_receipt_route(self):
        """无参数；源码包只上传一次，任务回执绑定原设备和目标路径，结果按回执散列读取。"""
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            work = path / 'workspace'
            work.mkdir()
            (work / 'main.py').write_text('print("fixture")', encoding='utf-8')
            router = CodingJobRouter(path, {'engine': 'codex', 'primaryDevice': 'fixture-device',
                'primaryInbox': str(path / 'inbox')})
            router.select_device = Mock(return_value='fixture-device')
            router.files = Mock()
            router.files.upload_file.return_value = None
            result = '完成'.encode('utf-8')
            digest = hashlib.sha256(result).hexdigest()
            router.files.read_file.return_value = result
            router.gateway = Mock()
            router.gateway.dispatch.return_value = {
                'ok': True, 'state': 'done', 'resultPath': 'result.txt',
                'resultBytes': len(result), 'resultSha256': digest,
                'patchPath': 'patch.diff', 'patchBytes': 0,
                'patchSha256': hashlib.sha256(b'').hexdigest()}
            router.files.read_file.side_effect = [result, b'']
            started = router.start_task('远端测试', work=work, timeout=30)
            reply = router.result_task(started['jobId'], with_patch=True)
            self.assertEqual(reply['text'], '完成')
            router.files.upload_file.assert_called_once()
            upload = router.files.upload_file.call_args.args
            self.assertEqual(upload[0], 'fixture-device')
            self.assertTrue(upload[2].endswith('.zip'))
            command = router.gateway.dispatch.call_args_list[0].args
            self.assertEqual(command[0], 'fixture-device')
            self.assertEqual(command[1], 'codex_job')
            self.assertEqual(command[2]['action'], 'start')
            self.assertEqual(command[2]['archive'], upload[2])
