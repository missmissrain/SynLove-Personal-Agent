"""功能：验证 Facts 服务的终端状态只读协议。

实现：启动临时 HTTP 服务并注入终端查询器，不访问真实设备库。
注册参数：无；由 unittest 自动发现。
"""
import socket
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "backend-service"))

from facts.FactsClient import FactsClient
from facts.FactsService import FactsService


class FactsDevicesTests(unittest.TestCase):
    """终端状态必须经 Facts 服务返回并带协议身份。"""

    def test_devices_snapshot(self):
        """无参数；注入设备读取器后客户端能读取完整列表。"""
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        service = FactsService(".", port=port,
                               devices=lambda: {"checkedAt": 123, "devices": [
                                   {"id": "phone", "online": True, "enabled": True}]})
        thread = threading.Thread(target=service.start, daemon=True)
        thread.start()
        try:
            deadline = time.time() + 3
            client = FactsClient("http://127.0.0.1:%d" % port)
            while time.time() < deadline:
                try:
                    value = client.devices()
                    self.assertEqual(value["devices"][0]["id"], "phone")
                    break
                except RuntimeError:
                    time.sleep(0.02)
            else:
                self.fail("Facts 服务未启动")
        finally:
            if service.server:
                service.server.shutdown()
                service.server.server_close()


if __name__ == "__main__":
    unittest.main()
