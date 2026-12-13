"""功能：验证 Core 状态探针使用 ServiceCatalog 登记的端点。

实现：使用临时目录配置和自定义端口，确认状态探针不会回退到旧固定端口。
注册参数：无。测试不启动业务服务，仅验证端点解析链路。
"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import tempfile
import threading
import time
import unittest
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from coreService.CoreServiceHost import CoreServiceHost
from kernel.transport.HttpJson import JsonHttpClient


class CoreStatusCatalogTests(unittest.TestCase):
    """Core 状态探针目录解析测试。"""

    def test_custom_core_and_channel_endpoints_are_registered(self):
        """验证 Harness 与微信注入口端口来自目录配置。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "serviceConfig.json"
            config.write_text(json.dumps({
                "version": 1,
                "services": {
                    "core": {"baseURL": "http://127.0.0.1:18790/v1",
                             "webURL": "http://127.0.0.1:13080",
                             "upstreamURL": "http://127.0.0.1:13082",
                             "management": "managed", "timeoutSeconds": 30},
                    "channels": {"baseURL": "http://127.0.0.1:18005/v1",
                                 "weixinAdminURL": "http://127.0.0.1:13081",
                                 "management": "managed", "timeoutSeconds": 30},
                },
            }), encoding="utf-8")
            catalog = ServiceCatalog(config, root=root)
            self.assertEqual(catalog.get_service("core")["webURL"], "http://127.0.0.1:13080")
            self.assertEqual(catalog.get_service("channels")["weixinAdminURL"], "http://127.0.0.1:13081")

    def test_core_status_probes_registered_ports(self):
        """真实Core路由读取登记的HTTP身份；微信端口不可达也不影响Core就绪。"""
        class Probe(BaseHTTPRequestHandler):
            """本机HTTP夹具；网页与轻量Core身份由同一随机服务提供。"""
            def do_GET(self):
                """无参数；只返回Core轻量协议，不创建会话或请求模型。"""
                body = json.dumps({"ok": True, "service": "core-conversation", "protocol": 1}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                """_args为请求日志；测试不输出HTTP访问内容。"""
                return

        probe = ThreadingHTTPServer(("127.0.0.1", 0), Probe)
        worker = threading.Thread(target=probe.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 3)
        self.addCleanup(probe.server_close)
        self.addCleanup(probe.shutdown)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "serviceConfig.json"
            config.write_text(json.dumps({
                "version": 1,
                "services": {
                    "core": {"baseURL": "http://127.0.0.1:18790/v1",
                             "webURL": f"http://127.0.0.1:{probe.server_port}",
                             "upstreamURL": "http://127.0.0.1:13082",
                             "management": "managed",
                             "timeoutSeconds": 30},
                    "primaryAgent": {"baseURL": f"http://127.0.0.1:{probe.server_port}"},
                    "channels": {"baseURL": "http://127.0.0.1:18005/v1",
                                 "weixinAdminURL": "http://127.0.0.1:1",
                                 "management": "managed", "timeoutSeconds": 30},
                },
            }), encoding="utf-8")
            catalog = ServiceCatalog(config, root=root)
            host = CoreServiceHost("core", catalog, root=root)
            thread = threading.Thread(target=host.serve, args=("127.0.0.1", 0), daemon=True)
            thread.start()
            try:
                for _ in range(100):
                    if host.server is not None:
                        break
                    time.sleep(0.01)
                port = host.server.server_address[1]
                value = JsonHttpClient(proxy=False).request_json(
                    "GET", f"http://127.0.0.1:{port}/v1/core-status")
                self.assertEqual(value, {"harness": True, "conversation": True})
            finally:
                if host.server is not None:
                    host.server.shutdown()
                thread.join(10)


if __name__ == "__main__":
    unittest.main()
