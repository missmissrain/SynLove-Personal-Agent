"""功能：验证统一插件 HTTP 的鉴权、范围隔离、附件与旧服务退役。
实现：临时附件目录和随机回环端口，使用真实 MCP 清单，不访问外部模型。
注册参数：无；测试只在临时目录写状态。
"""

import json
import os
import tempfile
import threading
import unittest
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from kernel.storage.OperationRepository import OperationRepository
from kernel.process.ServiceLease import ServiceLease
from kernel.transport.ServiceTransport import ServiceTransport
from coreService.CoreServiceHost import CoreServiceHost
from microServices.ServiceManager import ServiceManager
from kernel.storage.ArtifactStore import ArtifactStore
from pluginService.service.PluginHttpHandler import PluginHttpHandler
from pluginService.service.PluginServiceApp import PluginServiceApp
from pluginService.service.mcp.PluginMcp import PluginMcp


ROOT = Path(__file__).resolve().parents[1]


class MicroServiceTests(unittest.TestCase):
    """统一插件入口与仍归 Core/Coding 的旧宿主边界。"""

    def setUp(self):
        """无参数；创建隔离附件库与受鉴权的真实插件 HTTP 服务。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        app = PluginServiceApp(ROOT / "pluginService", data_roots={"crawler": self.root,
                                                                    "video": self.root})
        service = SimpleNamespace(token="isolated-key", app=app, mcp=PluginMcp(app),
                                  files=ArtifactStore(self.root / "files"), server=None)
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(PluginHttpHandler, service=service))
        service.server = server
        self.service = service
        self.thread = threading.Thread(target=server.serve_forever, daemon=True)
        self.thread.start()
        self.env = patch.dict(os.environ, {"SYNLOVE_TEST_PLUGIN_KEY": "isolated-key"})
        self.env.start()
        self.cfg = {"baseURL": f"http://127.0.0.1:{server.server_port}",
                    "management": "external", "timeoutSeconds": 5,
                    "apiKeyEnv": "SYNLOVE_TEST_PLUGIN_KEY", "serviceProtocol": "plugin"}
        self.client = ServiceTransport(self.cfg)

    def tearDown(self):
        """无参数；关闭 HTTP 线程和临时目录。"""
        self.service.server.shutdown()
        self.thread.join(10)
        self.service.server.server_close()
        self.env.stop()
        self.temp.cleanup()

    def test_scope_and_authentication(self):
        """无参数；视频与抓取工具目录按插件隔离，错误令牌不能调用。"""
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
        for owner, expected in (("video", "video_digest"), ("crawler", "crawler_fetch")):
            reply = json.loads(self.client.request("POST", "/mcp/" + owner, body))
            names = {row["name"] for row in reply["result"]["tools"]}
            self.assertIn(expected, names)
            self.assertTrue(all(name.startswith("crawler_") if owner == "crawler"
                                else name.startswith("video_") for name in names))
        with patch.dict(os.environ, {"SYNLOVE_TEST_PLUGIN_KEY": "wrong"}):
            with self.assertRaisesRegex(RuntimeError, "401"):
                self.client.request("POST", "/mcp/video", body)

    def test_file_roundtrip_and_traversal(self):
        """无参数；附件以不透明 ID 往返，拒绝目录穿越。"""
        path = self.root / "input.mp4"
        path.write_bytes(b"isolated-media")
        key = self.client.upload(path)
        self.assertEqual(self.client.download(key), path.read_bytes())
        with self.assertRaises(ValueError):
            self.service.files.resolve("../secret.json")

    def test_retired_host_roles_are_rejected(self):
        """无参数；旧视频和抓取宿主不能重新成为第二套执行入口。"""
        self.assertEqual(CoreServiceHost.SERVICES, ("core",))
        with patch.object(ServiceManager, "_service") as lookup:
            manager = ServiceManager.__new__(ServiceManager)
            for name in ("video", "crawler", "coding"):
                with self.assertRaises(ValueError):
                    manager.ensure_service(name)
            lookup.assert_not_called()

    def test_operation_repository_keeps_unknown_result(self):
        """无参数；Core/Coding 崩溃后保留旧操作结果未知的语义。"""
        path = self.root / "operations.sqlite"
        store = OperationRepository(path)
        store.begin("interrupted", {"method": "tools/call"})
        self.assertEqual(OperationRepository(path).get("interrupted")["state"], "unknown")

    def test_service_lease_rejects_second_owner(self):
        """无参数；同一状态目录不允许两个宿主持有相同租约。"""
        lease = ServiceLease(self.root / "service.lock").acquire()
        try:
            with self.assertRaises(RuntimeError):
                ServiceLease(self.root / "service.lock").acquire()
        finally:
            lease.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
