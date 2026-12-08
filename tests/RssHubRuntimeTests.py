"""功能：验证抓取插件对本机 RSSHub 的资产发现和启动复用，使用临时 Node 服务。"""

import os
import shutil
import socket
import tempfile
import unittest
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

from kernel.process.ProcessManager import ProcessManager
from kernel.transport.HttpJson import JsonHttpClient
from pluginService.plugins.crawler.operations.RssHubRuntime import RssHubRuntime


class RssHubRuntimeTests(unittest.TestCase):
    """测试只在临时目录与回环网络中运行。"""

    def test_occupied_port_requires_health_endpoint(self):
        """临时 HTTP 服务在健康路径返回 404，运行时应标记异常。"""
        class Handler(BaseHTTPRequestHandler):
            """响应普通 HTTP 请求并模拟健康接口缺失。"""
            def do_GET(self):
                """返回 404 模拟错误服务。"""
                self.send_response(404)
                self.end_headers()

        with tempfile.TemporaryDirectory() as folder, HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                cfg = {"management": "managed", "port": server.server_port}
                self.assertEqual(RssHubRuntime(folder).ensure(cfg, os.environ), "port_unhealthy")
            finally:
                server.shutdown()
                thread.join()

    @unittest.skipUnless(shutil.which("node"), "本机缺少 Node")
    def test_discover_legacy_build_and_reuse_running_service(self):
        """无参数；旧构建保留原位置，真实进程启动一次并能在回环响应。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            entry = root / "rsshub/RSSHub/dist/index.mjs"
            entry.parent.mkdir(parents=True)
            entry.write_text("import { createServer } from 'node:http';\n"
                             "createServer((req, res) => res.end('{\"ok\":true}'))"
                             ".listen(Number(process.env.PORT), process.env.HOST);\n", encoding="utf-8")
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            manager = ProcessManager(root)
            service = RssHubRuntime(root, manager)
            config = {"management": "managed", "port": port}
            env = {**os.environ, "DSH_NODE": shutil.which("node")}
            self.assertEqual(service.ensure({"management": "external", "port": port}, env), "external")
            self.assertFalse((root / "runtime/rsshub.pid").exists())
            try:
                self.assertEqual(service.ensure(config, env), "started")
                pid = int((root / "runtime/rsshub.pid").read_text(encoding="utf-8"))
                self.assertEqual(RssHubRuntime(root).ensure(config, env), "already_running")
                self.assertEqual(manager.status("rsshub")["pid"], pid)
                client = JsonHttpClient(f"http://127.0.0.1:{port}", token=None, timeout=2)
                self.assertEqual(client.request_json("GET", "/"), {"ok": True})
            finally:
                manager.stop_all()
