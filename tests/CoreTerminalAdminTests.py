"""功能：验证控制台经过 Core 固定路由调用终端管理器。
实现：隔离目录和终端客户端替身检查鉴权、动作白名单、命令编号及配置状态。
注册参数：无；默认不连接实际终端，也不读取真实私有令牌。
"""

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from coreService.CoreServiceHost import CoreServiceHost
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.terminal.TerminalGateway import TerminalGateway
from kernel.transport.HttpJson import JsonHttpClient


class CoreTerminalAdminTests(unittest.TestCase):
    """检查真实 Core HTTP 宿主和终端网关的固定动作边界。"""

    def setUp(self):
        """无参数；在临时目录启动带 Bearer 鉴权的 Core HTTP。"""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        config = self.root / "serviceConfig.json"
        source = Path(__file__).resolve().parents[1] / "config/serviceConfig.example.json"
        data = json.loads(source.read_text(encoding="utf-8-sig"))
        data["services"]["core"]["apiKeyEnv"] = "CORE_TERMINAL_TEST_KEY"
        config.write_text(json.dumps(data), encoding="utf-8")
        env = patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(config),
                                   "CORE_TERMINAL_TEST_KEY": "fixture"})
        env.start()
        self.addCleanup(env.stop)
        self.host = CoreServiceHost("core", ServiceCatalog(config), root=self.root)
        self.calls = []

        def request_json(method, path, body=None):
            """method/path/body 为 Core 转发参数；记录并返回隔离终端回执。"""
            self.calls.append((method, path, body))
            return {"ok": True, "path": path, "hostDeviceId": "serverFixture"}

        client = SimpleNamespace(request_json=request_json)
        self.host.terminal_admin.gateway = TerminalGateway(self.root, client=client)
        worker = threading.Thread(target=self.host.serve, args=("127.0.0.1", 0), daemon=True)
        worker.start()
        limit = time.monotonic() + 5
        while self.host.server is None and worker.is_alive() and time.monotonic() < limit:
            time.sleep(.01)
        self.assertIsNotNone(self.host.server)
        self.addCleanup(lambda: (self.host.server.shutdown(), worker.join(5)))
        self.http = JsonHttpClient("http://127.0.0.1:%d/v1" % self.host.server.server_port,
                                   token="fixture")

    def test_fixed_management_route_and_configuration(self):
        """无参数；配置状态、健康和命令查询只走固定路由。"""
        value = self.http.request_json("GET", "/core/terminal?kind=configuration")
        self.assertEqual(value, {"ok": True, "configured": False})
        bridge = self.root / "config/terminalConnection.json"
        bridge.parent.mkdir(parents=True)
        bridge.write_text("{}", encoding="utf-8")
        status, _ = self.http.request_response("GET", "/core/terminal?kind=configuration",
                                               accept_errors=True)
        self.assertEqual(status, 400)
        bridge.write_text(json.dumps({"adminURL": "http://127.0.0.1:17864",
                                      "adminToken": "fixture"}), encoding="utf-8")
        self.assertTrue(self.http.request_json("GET", "/core/terminal?kind=configuration")["configured"])
        self.assertEqual(self.http.request_json("GET", "/core/terminal?kind=health")["hostDeviceId"],
                         "serverFixture")
        self.http.request_json("POST", "/core/terminal?kind=command",
                               {"deviceId": "phone", "command": {"type": "probe"}})
        self.http.request_json("GET", "/core/terminal?kind=result&id=probe_1")
        self.assertEqual(self.calls, [
            ("GET", "/v1/health", None),
            ("POST", "/v1/commands", {"deviceId": "phone", "command": {"type": "probe"}}),
            ("GET", "/v1/commands/probe_1", None),
        ])

    def test_rejects_unknown_action_bad_id_and_cross_origin(self):
        """无参数；危险路径、错误方法、跨源和无凭据请求均不达终端。"""
        for method, path, body in (("GET", "/core/terminal?kind=release", None),
                                   ("GET", "/core/terminal?kind=result&id=..", None),
                                   ("GET", "/core/terminal?kind=command", None),
                                   ("POST", "/core/terminal?kind=health", b"{}"),
                                   ("POST", "/core/terminal?kind=command",
                                    b'{"deviceId":"phone","command":{"type":"shell.exec"}}')):
            status, _ = self.http.request_response(method, path, body, accept_errors=True)
            self.assertEqual(status, 400)
        status, _ = self.http.request_response("GET", "/core/terminal?kind=health", None,
            headers={"Origin": "https://foreign.example"}, accept_errors=True)
        self.assertEqual(status, 403)
        plain = JsonHttpClient(self.http.base)
        status, _ = plain.request_response("GET", "/core/terminal?kind=health", None,
                                           accept_errors=True)
        self.assertEqual(status, 401)
        self.assertEqual(self.calls, [])
