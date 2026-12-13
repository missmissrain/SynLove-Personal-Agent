"""功能：验证 Facts 服务的终端状态只读协议。

实现：启动临时 HTTP 服务并注入终端查询器，不访问真实设备库。
注册参数：无；由 unittest 自动发现。
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import HTTPServer
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = Path(os.environ.get("SYNLOVE_BACKEND_SERVICE_ROOT") or
                    ROOT.parent / "backend-service").resolve()
sys.path.insert(0, str(BACKEND_ROOT))
sys.path.insert(0, str(ROOT.parent / "terminal-pc"))

from facts.FactsClient import FactsClient
from facts.FactsService import FactsService
from facts.DeviceFactStore import DeviceFactStore
from terminalService.fleetService.TerminalAdminHandler import TerminalAdminHandler
from terminalService.fleetService.TerminalManager import TerminalManager
from kernel.transport.HttpJson import JsonHttpClient


def observations(seen=0, lease=0):
    """seen/lease 为测试心跳与租约时间戳；返回终端原始观测。"""
    return {"offlineSeconds": 60, "devices": [{"id": "phone", "enabled": 1, "identityReady": True,
            "adapterSupported": True, "lastSeen": seen, "leaseUntil": lease}]}


class FactsDevicesTests(unittest.TestCase):
    """终端状态必须经 Facts 服务返回并带协议身份。"""

    def setUp(self):
        """无参数；临时目录和操作系统分配的端口隔离真实状态与监听冲突。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = DeviceFactStore(Path(self.temp.name) / "facts-devices.sqlite")
        self.service = FactsService(self.temp.name, port=0, device_store=self.store)
        self.thread = threading.Thread(target=self.service.serve_forever, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 3
        while self.service.server is None and self.thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(self.service.server)
        self.client = FactsClient("http://127.0.0.1:%d" % self.service.server.server_port)
        self.http = JsonHttpClient(self.client.transport.cfg['baseURL'])

    def tearDown(self):
        """无参数；关闭测试服务器并等待持有线程退出，回收临时目录。"""
        self.service.server.shutdown()
        self.service.server.server_close()
        self.thread.join(3)

    def test_devices_snapshot(self):
        """无参数；注入设备读取器后客户端能读取完整列表。"""
        self.service.devices = observations
        self.service.refresh_devices()
        self.assertEqual(self.client.devices()["devices"][0]["id"], "phone")
        self.service.devices = lambda: (_ for _ in ()).throw(RuntimeError("terminal down"))
        self.assertEqual(self.client.devices()["devices"][0]["id"], "phone")

    def test_rejected_body_preserves_400_and_next_health_request(self):
        """超过业务上限但小于公共消费上限的正文应连续返回400，且不进入状态写入。"""
        with patch.object(self.store, 'replace') as replace:
            for _ in range(5):
                status, _ = self.http.request_response('POST', '/v1/facts/presence',
                                                       b'x' * 65537, accept_errors=True)
                self.assertEqual(status, 400)
                self.assertTrue(self.http.request_json('GET', '/health')['ok'])
            replace.assert_not_called()

    def test_activation_routes_are_retired_from_facts(self):
        """主动决策不再驻留事实服务，旧查询和复核接口明确404。"""
        for method, path, body in (("GET", "/v1/facts/activation", None),
                                   ("POST", "/v1/facts/activation/route", {"deviceId": "source"})):
            with self.assertRaises(HTTPError) as caught:
                self.http.request_json(method, path, body)
            self.assertEqual(caught.exception.code, 404)
            caught.exception.close()

    def test_failure_returns_status_and_recovers(self):
        """无参数；采集失败后只提供尚未过期的状态，恢复后返回新快照。"""
        def failed():
            """无参数；模拟含敏感正文的终端异常。"""
            raise RuntimeError("fixture-private-token")

        with patch("facts.DeviceFactStore.time.time", return_value=100) as now:
            self.service.devices = lambda: observations(90, 110)
            self.service.refresh_devices()
            self.service.devices = failed
            with self.assertRaises(RuntimeError):
                self.service.refresh_devices()
            now.return_value = 114
            self.assertTrue(self.client.devices()["devices"][0]["online"])
            now.return_value = 115
            with self.assertRaises(HTTPError) as caught:
                self.http.request_json("GET", "/v1/facts/devices")
            with caught.exception as error:
                self.assertEqual(error.code, 503)
                self.assertNotIn(b"fixture-private-token", error.read())
            self.service.devices = lambda: {"offlineSeconds": 60, "devices": []}
            self.service.refresh_devices()
            self.assertEqual(self.client.devices(), {"checkedAt": 115, "devices": []})

    def test_missing_store_never_calls_collector(self):
        """无参数；空仓储返回503，移除仓储后也禁止 HTTP 直接触发采集。"""
        with patch.object(self.service, "devices") as reader:
            with self.assertRaises(HTTPError) as caught:
                self.http.request_json("GET", "/v1/facts/devices")
            with caught.exception as error:
                self.assertEqual(error.code, 503)
            self.service.device_store = None
            with self.assertRaises(HTTPError) as caught:
                self.http.request_json("GET", "/v1/facts/devices")
            with caught.exception as error:
                self.assertEqual(error.code, 503)
            reader.assert_not_called()

    def test_device_store_owns_last_snapshot(self):
        """采集器更新后，Facts API 从自有仓储读取最近快照。"""
        self.service.devices = observations
        self.service.refresh_devices()
        self.assertEqual(self.client.devices()["devices"][0]["id"], "phone")

    def test_heartbeat_and_lease_expire_independently(self):
        """同一采集快照中，租约到期与心跳过期分别生效。"""
        with patch("facts.DeviceFactStore.time.time", return_value=100) as clock:
            self.service.devices = lambda: observations(45, 101)
            self.service.refresh_devices()
            row = self.client.devices()["devices"][0]
            self.assertIs(row["enabled"], True)
            self.assertTrue(row["leaseActive"])
            self.assertTrue(row["online"])
            clock.return_value = 101
            row = self.client.devices()["devices"][0]
            self.assertFalse(row["leaseActive"])
            self.assertTrue(row["online"])
            clock.return_value = 105
            self.assertEqual(self.client.devices()["devices"][0]["status"], "offline")

    def test_missing_lease_is_unknown_without_changing_heartbeat(self):
        """无参数；真实HTTP保留未采集租约为未知，不把未知租约误报为过期。"""
        for missing in (False, True):
            value = observations(time.time(), None)
            if missing:
                del value["devices"][0]["leaseUntil"]
            self.service.devices = lambda: value
            self.service.refresh_devices()
            row = self.client.devices()["devices"][0]
            self.assertIsNone(row["leaseActive"])
            self.assertTrue(row["online"])
        self.service.devices = lambda: observations(time.time(), 0)
        self.service.refresh_devices()
        self.assertIs(self.client.devices()["devices"][0]["leaseActive"], False)

    def test_terminal_http_observations_are_projected_only_in_facts(self):
        """无参数；通过真实终端接口采集预登记设备观测，再通过 Facts HTTP 读取状态。"""
        root = Path(self.temp.name)
        manager = TerminalManager({"runtimeDir": root / "terminal", "keyPath": root / "server.pem",
                                   "voiceGatewayURL": "http://127.0.0.1:8812"})
        self.addCleanup(manager.close)
        manager.store.reserve_device({"deviceId": "board", "kind": "embedded"})
        with HTTPServer(("127.0.0.1", 0), TerminalAdminHandler) as terminal:
            terminal.manager = manager
            terminal.token = "fixture"
            terminal.node = SimpleNamespace(connected=False)
            worker = threading.Thread(target=terminal.serve_forever)
            worker.start()
            try:
                url = f"http://127.0.0.1:{terminal.server_port}"
                http = JsonHttpClient(url, token="fixture")
                self.service.devices = lambda: http.request_json("GET", "/v1/device-observations")
                observed = self.service.refresh_devices()["devices"][0]
                self.assertNotIn("online", observed)
                self.assertNotIn("publicKey", observed)
                result = self.client.devices()["devices"][0]
                self.assertEqual(result["id"], "board")
                self.assertEqual(result["status"], "reserved")
                self.assertFalse(result["online"])
            finally:
                terminal.shutdown()
                worker.join()


if __name__ == "__main__":
    unittest.main()
