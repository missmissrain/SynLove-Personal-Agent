"""功能：验证抓取插件对本机 RSSHub 的资产发现和启动复用，使用临时 Node 服务。"""

import os
import shutil
import socket
import tempfile
import unittest
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager
from kernel.transport.HttpJson import JsonHttpClient
from pluginService.plugins.crawler.operations.RssHubRuntime import RssHubRuntime


class RssHubRuntimeTests(unittest.TestCase):
    """测试只在临时目录与回环网络中运行。"""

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
