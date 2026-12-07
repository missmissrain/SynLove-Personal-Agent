"""功能：验证 Facts 服务的终端状态只读协议。

实现：启动临时 HTTP 服务并注入终端查询器，不访问真实设备库。
注册参数：无；由 unittest 自动发现。
"""
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "backend-service"))

from facts.FactsClient import FactsClient
from facts.FactsService import FactsService
from facts.DeviceFactStore import DeviceFactStore
from kernel.transport.HttpJson import JsonHttpClient


class FactsDevicesTests(unittest.TestCase):
    """终端状态必须经 Facts 服务返回并带协议身份。"""

    def setUp(self):
        """无参数；临时目录和操作系统分配的端口隔离真实状态与监听冲突。"""
        self.temp = tempfile.TemporaryDirectory()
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
        self.temp.cleanup()

    def test_devices_snapshot(self):
        """无参数；注入设备读取器后客户端能读取完整列表。"""
        self.service.devices = lambda: {"checkedAt": 123, "devices": [
            {"id": "phone", "online": True, "enabled": True}]}
        self.service.refresh_devices()
        self.assertEqual(self.client.devices()["devices"][0]["id"], "phone")

    def test_activation_routes_are_retired_from_facts(self):
        """主动决策不再驻留事实服务，旧查询和复核接口明确404。"""
        for method, path, body in (("GET", "/v1/facts/activation", None),
                                   ("POST", "/v1/facts/activation/route", {"deviceId": "source"})):
            with self.assertRaises(HTTPError) as caught:
                self.http.request_json(method, path, body)
            self.assertEqual(caught.exception.code, 404)
            caught.exception.close()

    def test_failure_returns_status_and_recovers(self):
        """无参数；上游异常返回503且不回显异常正文，恢复后同一服务继续响应。"""
        self.service.device_store = None
        def failed():
            """无参数；模拟含敏感正文的终端异常。"""
            raise RuntimeError("fixture-private-token")

        self.service.devices = failed
        with self.assertRaises(HTTPError) as caught:
            self.http.request_json("GET", "/v1/facts/devices")
        with caught.exception as error:
            self.assertEqual(error.code, 503)
            self.assertNotIn(b"fixture-private-token", error.read())
        self.service.devices = lambda: {"devices": []}
        self.assertEqual(self.client.devices(), {"devices": []})

    def test_missing_and_invalid_readers_are_explicit(self):
        """无参数；缺少查询器与错误数据分别返回503和502。"""
        self.service.device_store = None
        for reader, status in [(None, 503), (lambda: {"devices": "invalid"}, 502)]:
            self.service.devices = reader
            with self.assertRaises(HTTPError) as caught:
                self.http.request_json("GET", "/v1/facts/devices")
            with caught.exception as error:
                self.assertEqual(error.code, status)

    def test_device_store_owns_last_snapshot(self):
        """采集器更新后，Facts API 从自有仓储读取最近快照。"""
        self.service.devices = lambda: {"checkedAt": 1, "devices": [{"id": "phone", "online": True}]}
        self.service.refresh_devices()
        self.assertEqual(self.client.devices()["devices"][0]["id"], "phone")
        self.service.devices = lambda: (_ for _ in ()).throw(RuntimeError("terminal down"))
        self.assertEqual(self.client.devices()["devices"][0]["id"], "phone")


if __name__ == "__main__":
    unittest.main()
