"""功能：验证 Core 所属压缩会话的脱敏 HTTP 查询。
实现：真实 Core 宿主、压缩会话和技能复盘调用方联测，检查鉴权、游标与失败。
注册参数：无；使用临时目录与本机随机端口，不访问私人会话。
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from coreService.SessionTranscript import encode_project_token
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.ServiceTransport import ServiceTransport
from microServices.ServiceHost import ServiceHost
from services.CoreSessionClient import CoreSessionClient


class CoreSessionApiTests(unittest.TestCase):
    """验证压缩会话只由 Core 读取，调用方仅获取脱敏素材。"""

    def setUp(self):
        """无参数；生成临时压缩会话并启动真实 Core HTTP。"""
        node = shutil.which("node")
        if not node:
            self.skipTest("需要 Node 的 Zstandard 压缩能力")
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.home = self.root / "runtime/dsh"
        self.session = self.home / "sessions" / encode_project_token(self.root.resolve()) / "main"
        self.session.mkdir(parents=True)
        self.stamp = int(time.time() * 1000) - 1000
        rows = [{"time": self.stamp, "type": "user/message",
                 "data": {"content": [{"type": "text", "text": "真实会话素材"}]}},
                {"time": self.stamp + 1, "type": "tool/result",
                 "data": {"message": {"content": [{"type": "tool-result", "isError": False,
                     "content": [{"type": "text", "text": "执行成功 token=private-fixture"}]}]}}}]
        raw = ("".join(json.dumps(row) + "\n" for row in rows)).encode()
        script = ("const z=require('node:zlib');"
                  "process.stdout.write(z.zstdCompressSync(Buffer.from('{\"type\":\"session\"}\\n')));"
                  "process.stdout.write(z.zstdCompressSync(require('node:fs').readFileSync(0)))")
        self.session_file = self.session / "session.v3.jsonl.zstd"
        self.session_file.write_bytes(subprocess.check_output([node, "-e", script], input=raw,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)))
        config = self.root / "ServiceConfig.json"
        config.write_text(json.dumps({"version": 1, "services": {"core": {
            "baseURL": "http://127.0.0.1:1/v1", "management": "external",
            "timeoutSeconds": 5, "apiKeyEnv": "CORE_SESSION_TEST_KEY",
            "terminalRuntime": False}}}), encoding="utf-8")
        self.env = patch.dict(os.environ, {"CORE_SESSION_TEST_KEY": "fixture-key",
                                        "SYNLOVE_SERVICE_CONFIG": str(config),
                                        "DSH_HOME": str(self.home)})
        self.env.start()
        registry = ServiceCatalog(config)
        self.host = ServiceHost("core", registry, root=self.root)
        self.thread = threading.Thread(target=self.host.serve, args=("127.0.0.1", 0), daemon=True)
        self.thread.start()
        for _ in range(100):
            if self.host.server and hasattr(self.host.server, "service"):
                break
            time.sleep(0.01)
        self.assertIsNotNone(self.host.server)
        self.cfg = {**registry.get_service("core"),
                    "baseURL": f"http://127.0.0.1:{self.host.server.server_port}/v1"}
        config.write_text(json.dumps({"version": 1, "services": {"core": self.cfg}}), encoding="utf-8")
        self.client = CoreSessionClient(self.root)

    def tearDown(self):
        """无参数；关闭 Core 宿主和临时目录。"""
        self.host.server.shutdown()
        self.thread.join(5)
        self.env.stop()
        self.temp.cleanup()

    def test_skill_review_uses_core_and_preserves_evidence(self):
        """无参数；真实 HTTP 返回会话与工具回执，技能调用方不打开会话文件。"""
        material = self.client.transcript(self.stamp - 1, self.stamp + 2)
        self.assertIn("真实会话素材", material["text"])
        self.assertIn("工具回执", material["text"])
        self.assertNotIn("private-fixture", material["text"])
        self.assertEqual(material["turns"], 1)
        from skills.config.configLoader import skillReviewConfig
        from skills.skillReviewService import run_once
        cfg = skillReviewConfig(self.root)
        with patch("skills.skillReviewService.ROOT", self.root), patch(
                "skills.skillReviewService.skillReviewer") as reviewer, patch(
                "skills.review.TimelineTranscript.MemoryClient",
                **{"return_value.read_entries.return_value": []}), patch(
                "skills.review.TimelineTranscript._task_rows", return_value=[]):
            reviewer.return_value.review.return_value = {"saved": [], "staged": [], "summary": "完成"}
            result = run_once(cfg, notify=False)
            self.assertTrue(result["ok"])
            self.assertIn("真实会话素材", reviewer.return_value.review.call_args.args[0]["text"])

    def test_auth_window_and_corrupt_session_fail_explicitly(self):
        """无参数；错误鉴权、无效窗口和损坏压缩文件不返回伪造空素材。"""
        with patch.dict(os.environ, {"CORE_SESSION_TEST_KEY": "wrong"}):
            with self.assertRaisesRegex(RuntimeError, "401"):
                self.client.transcript(self.stamp - 1, self.stamp + 2)
        with self.assertRaisesRegex(RuntimeError, "400"):
            self.client.transcript(self.stamp + 2, self.stamp - 1)
        self.session_file.write_bytes(b"broken")
        with self.assertRaisesRegex(RuntimeError, "502"):
            self.client.transcript(self.stamp - 1, self.stamp + 2)
        status = ServiceTransport(self.cfg).request("GET", "/core/tasks?operation=active_count")
        self.assertIn(b'"ok": true', status)


if __name__ == "__main__":
    unittest.main()
