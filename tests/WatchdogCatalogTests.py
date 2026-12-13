"""功能：验证守护器从统一目录读取目标、隔离外部重启并保持失败与恢复语义。
实现：临时配置、真实回环 HTTP 与进程替身；注册参数无，unittest 自动发现。
"""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from facts.ServiceWatchdog import ServiceWatchdog
from kernel.registry.ServiceCatalog import ServiceCatalog


class WatchdogCatalogTests(unittest.TestCase):
    """真实健康请求与隔离重启验证目录和守护器的共同契约。"""

    def setUp(self):
        """无参数；初始化临时根目录，退出时删除测试数据。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def make_watchdog(self, rows, services):
        """rows 为守护选择，services 为权威服务配置；返回正式守护器。"""
        path = self.root / "ServiceConfig.json"
        scoped = {**services, "console": {"management": "disabled"}}
        path.write_text(json.dumps({"version": 1, "services": scoped}), encoding="utf-8")
        catalog = ServiceCatalog(root=self.root, registry=ServiceCatalog(path), watchdog={
            "failThreshold": 2, "restartCooldownSeconds": 30, "maxRestartsPerHour": 1,
            "services": rows})
        return ServiceWatchdog(self.root, catalog=catalog, guardian=SimpleNamespace(snapshot=lambda: {"paused": False}))

    def test_qq_storage_uses_facts_and_keeps_legacy_path(self):
        """验证旧 QQ 配置仅用于定位数据，服务目录只登记 Facts。"""
        path = self.root / "ServiceConfig.json"
        def catalog(legacy, facts=None):
            """legacy 与 facts 为新旧账本配置，写入临时目录后读取。"""
            path.write_text(json.dumps({"version": 1, "services": {"qqstate": legacy,
                                                                  "facts": facts or {}}}), encoding="utf-8")
            return ServiceCatalog(path, root=self.root, watchdog={})

        legacy = {"mode": "remote", "databasePath": "legacy/qq.db"}
        with patch.dict(os.environ, {"SYNLOVE_QQSTATE_BASE_URL": ""}):
            old = catalog(legacy)
            self.assertEqual(old.qq_storage(), (self.root / "legacy/qq.db", False))
            self.assertNotIn("qqstate", old.services())
            with self.assertRaisesRegex(ValueError, "未知服务"):
                old.get_service("qqstate")
            configured = catalog({**legacy, "management": "external"}, {"qqDatabasePath": "facts/qq.db"})
            self.assertEqual(configured.qq_storage(), (self.root / "facts/qq.db", False))
            with self.assertRaisesRegex(ValueError, "qqDatabasePath"):
                catalog({**legacy, "management": "external"}).qq_storage()
            self.assertEqual(catalog({}).qq_storage(), (self.root / "runtime/qq-state.db", True))

    def test_real_http_uses_registered_address_and_credentials(self):
        """无参数；旧地址被目录覆盖，鉴权失败保持错误码，恢复后上线。"""
        calls = []

        class Handler(BaseHTTPRequestHandler):
            """测试健康入口，记录路径并校验测试令牌。"""

            def log_message(self, fmt, *args):
                """fmt/args 为请求日志；测试中静默。"""
                pass

            def do_GET(self):
                """无参数；返回健康响应或鉴权失败。"""
                calls.append(self.path)
                status = 200 if self.headers.get("Authorization") == "Bearer fixture" else 401
                self.send_response(status)
                self.end_headers()
                self.wfile.write(b'{}')

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            watchdog = self.make_watchdog([{"name": "state", "url": "http://127.0.0.1:1/old"}], {
                "state": {"baseURL": "http://127.0.0.1:%d/v1" % server.server_port,
                          "apiKeyEnv": "WATCHDOG_FIXTURE_KEY", "management": "external"}})
            self.assertEqual(watchdog.snapshot()["count"], {"total": 1, "online": 0, "offline": 0, "unknown": 1})
            with patch.dict(os.environ, {"WATCHDOG_FIXTURE_KEY": "wrong"}):
                watchdog.check_once()
                failed = watchdog.check_once()
            self.assertEqual(failed["count"]["offline"], 1)
            self.assertIn("401", failed["services"][0]["lastError"])
            with patch.dict(os.environ, {"WATCHDOG_FIXTURE_KEY": "fixture"}):
                self.assertEqual(watchdog.check_once()["count"]["online"], 1)
            self.assertEqual(calls, ["/v1/health"] * 3)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(3)

    def test_external_disabled_and_managed_restart_rules(self):
        """无参数；外部服务不可重启，禁用服务不探测，托管重启受频率限制。"""
        watchdog = self.make_watchdog([
            {"name": "state", "task": "fixture-external"},
            {"name": "plugins", "task": "fixture-disabled"},
            {"name": "session", "task": "fixture-managed"},
        ], {"state": {"management": "external", "baseURL": "http://127.0.0.1:1/v1"}, "plugins": {"management": "disabled"}})
        watchdog.process = Mock()
        watchdog.process.run.return_value = SimpleNamespace(returncode=0, stderr=b'')
        self.assertEqual([row["name"] for row in watchdog.services], ["state", "session"])
        with patch.object(watchdog, "_probe", return_value=(False, "offline")):
            watchdog.check_once()
            watchdog.check_once()
            watchdog.check_once()
        watchdog.process.run.assert_called_once_with(["schtasks", "/run", "/tn", "fixture-managed"], timeout=30)
        self.assertFalse(watchdog.snapshot()["services"][0]["restartable"])
        managed = watchdog.services[1]
        self.assertFalse(watchdog._restart(managed, watchdog.checked_at + 31))
        self.assertIn("一小时", watchdog.state["session"]["lastError"])

    def test_terminal_identity_and_recovery_use_managed_entry(self):
        """无参数；桥接存在时自动登记终端，拒绝旧实例并通过独立启动器恢复。"""
        config = self.root / "config"
        config.mkdir()
        (config / "terminalConnection.json").write_text("{}", encoding="utf-8")
        watchdog = self.make_watchdog([], {"terminal": {
            "baseURL": "http://127.0.0.1:17864", "management": "managed"}})
        self.assertEqual([row["name"] for row in watchdog.services], ["terminal"])
        self.assertTrue(watchdog.snapshot()["services"][0]["restartable"])
        with patch("facts.ServiceWatchdog.JsonHttpClient") as client, \
                patch("services.StartupServices.StartupServices.start_terminal_service",
                      return_value={"state": "started"}) as start:
            client.return_value.request_json.return_value = {
                "ok": True, "service": "terminal", "protocol": 1, "owner": "legacy"}
            watchdog.check_once()
            self.assertEqual(watchdog.check_once()["count"]["offline"], 1)
            start.assert_called_once()
            client.return_value.request_json.return_value["owner"] = "terminalService"
            self.assertEqual(watchdog.check_once()["count"]["online"], 1)

    def test_terminal_explicit_watchdog_disable(self):
        """无参数；终端健康守护被明确关闭时不自动补回。"""
        config = self.root / "config"
        config.mkdir()
        (config / "terminalConnection.json").write_text("{}", encoding="utf-8")
        watchdog = self.make_watchdog([], {"terminal": {
            "baseURL": "http://127.0.0.1:17864", "management": "managed",
            "watchdog": {"enabled": False}}})
        self.assertEqual(watchdog.services, [])
