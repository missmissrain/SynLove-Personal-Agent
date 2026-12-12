"""功能：验证压缩设置由 Core HTTP 独占，控制台不直接读写 preset。
实现：隔离 Harness preset、真实 Core 回环服务、Node 跨语言客户端。
注册参数：无；临时目录和端口均在测试内创建。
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
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import JsonHttpClient
from coreService.CoreServiceHost import CoreServiceHost
class CoreCompactionApiTests(unittest.TestCase):
    def setUp(self):
        """无参数；启动隔离 Core，并写入带 CRLF 的 Harness preset。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        home = self.root / "dsh"
        self.preset = home / ".agent-presets/weixin-lite/agent.cordis.yml"
        self.preset.parent.mkdir(parents=True)
        self.preset.write_bytes(b"start: keep\r\n  compressionBudget: 40000\r\n  retainTokens: 8000\r\n  maxTokens: 128000\r\nend: keep\r\n")
        cfg = self.root / "services.json"
        cfg.write_text(json.dumps({"version": 1, "services": {"core": {
            "baseURL": "http://127.0.0.1:1/v1", "management": "external",
            "timeoutSeconds": 5, "apiKeyEnv": "CORE_COMPACTION_TEST_KEY"}}}), encoding="utf-8")
        env = patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(cfg), "DSH_HOME": str(home),
                                   "CORE_COMPACTION_TEST_KEY": "fixture"})
        env.start()
        self.addCleanup(env.stop)
        self.host = CoreServiceHost("core", ServiceCatalog(cfg), root=self.root)
        thread = threading.Thread(target=self.host.serve, args=("127.0.0.1", 0), daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        while self.host.server is None and thread.is_alive() and time.monotonic() < deadline: time.sleep(.01)
        self.assertIsNotNone(self.host.server)
        self.addCleanup(lambda: (self.host.server.shutdown(), thread.join(5)))
        self.http = JsonHttpClient("http://127.0.0.1:%d/v1" % self.host.server.server_port, token="fixture")
        os.environ["SYNLOVE_CORE_BASE_URL"] = self.http.base
        os.environ["SYNLOVE_CORE_WEBURL"] = self.http.base.removesuffix("/v1")
        os.environ["SYNLOVE_CORE_API_KEY"] = "fixture"
        data = json.loads(cfg.read_text(encoding="utf-8"))
        data["services"]["core"]["baseURL"] = self.http.base
        cfg.write_text(json.dumps(data), encoding="utf-8")
    def test_read_save_preserves_preset_and_backup(self):
        """读写经 Core，保持其余 YAML、CRLF，并生成一次备份。"""
        before = self.preset.read_bytes()
        value = self.http.request_json("GET", "/core/compaction")
        self.assertEqual((value["compressionBudget"], value["retainTokens"], value["maxTokens"]),
                         (40000, 8000, 128000))
        self.http.request_json("POST", "/core/compaction", {"compressionBudget": 50000, "retainTokens": 9000})
        changed = self.preset.read_bytes()
        self.assertIn(b"compressionBudget: 50000\r\n", changed)
        self.assertIn(b"retainTokens: 9000\r\n", changed)
        self.assertIn(b"maxTokens: 128000\r\nend: keep\r\n", changed)
        self.assertEqual(next(self.preset.parent.glob(self.preset.name + ".bak-*")).read_bytes(), before)
    def test_invalid_and_missing_fields_do_not_write(self):
        """无效范围、布尔值和缺失字段返回错误且保留原字节。"""
        before = self.preset.read_bytes()
        for body in ({"compressionBudget": 1, "retainTokens": 8000},
                     {"compressionBudget": True, "retainTokens": 8000},
                     {"compressionBudget": 50000}):
            status, _ = self.http.request_response("POST", "/core/compaction", json.dumps(body).encode(), accept_errors=True)
            self.assertEqual(status, 400)
        self.assertEqual(self.preset.read_bytes(), before)
        self.preset.write_bytes(b"compressionBudget: 40000\r\nend: keep\r\n")
        status, _ = self.http.request_response("POST", "/core/compaction",
            json.dumps({"compressionBudget": 50000, "retainTokens": 9000}).encode(), accept_errors=True)
        self.assertEqual(status, 400)
        self.assertEqual(self.preset.read_bytes(), b"compressionBudget: 40000\r\nend: keep\r\n")
    @unittest.skipUnless(shutil.which("node"), "本机缺少 Node")
    def test_console_client_reads_and_writes_core(self):
        """Node 控制台客户端通过目录和真实 HTTP 修改 Core preset。"""
        root = Path(__file__).resolve().parents[1]
        script = """import { DashboardStore } from './console/dashboard/DashboardStore.mjs';
          import { ServiceCatalogProjection } from './console/ServiceCatalogProjection.mjs';
          const store = new DashboardStore({ project: process.argv[1], env: process.env });
          store.set_directory({services:{core:new ServiceCatalogProjection(process.argv[1]).service('core')}});
          const client = store.endpoint('core').client;
          const before = await client.request('GET', '/core/compaction');
          const saved = await client.request('POST', '/core/compaction', {compressionBudget: 60000, retainTokens: 10000});
          console.log(JSON.stringify({before, saved}));"""
        result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script, str(self.root)],
                                cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["before"]["compressionBudget"], 40000)
        self.assertIn(b"compressionBudget: 60000", self.preset.read_bytes())
