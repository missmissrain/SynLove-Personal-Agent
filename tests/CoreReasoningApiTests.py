"""功能：验证思考强度配置归 Core 所有并供控制台通过 HTTP 使用。
实现：临时项目、真实回环 Core 宿主和受鉴权请求，不调用模型。
注册参数：无。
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


class CoreReasoningApiTests(unittest.TestCase):
    """Core 保存配置后，运行时读取同一份角色设置。"""

    def setUp(self):
        """无参数；创建隔离配置并启动真实 Core HTTP。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        cfg = self.root / "ServiceConfig.json"
        cfg.write_text(json.dumps({"version": 1, "services": {"core": {
            "baseURL": "http://127.0.0.1:1/v1", "management": "external",
            "timeoutSeconds": 5, "apiKeyEnv": "CORE_REASONING_TEST_KEY"}}}),
            encoding="utf-8")
        env = patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(cfg),
                                   "CORE_REASONING_TEST_KEY": "fixture"})
        env.start()
        self.addCleanup(env.stop)
        self.host = CoreServiceHost("core", ServiceCatalog(cfg), root=self.root)
        thread = threading.Thread(target=self.host.serve, args=("127.0.0.1", 0), daemon=True)
        thread.start()
        limit = time.monotonic() + 5
        while self.host.server is None and thread.is_alive() and time.monotonic() < limit:
            time.sleep(.01)
        self.assertIsNotNone(self.host.server)
        self.addCleanup(lambda: (self.host.server.shutdown(), thread.join(5)))
        self.http = JsonHttpClient("http://127.0.0.1:%d/v1" % self.host.server.server_port,
                                   token="fixture")
        os.environ["SYNLOVE_CORE_BASE_URL"] = self.http.base
        os.environ["SYNLOVE_CORE_WEBURL"] = self.http.base.removesuffix("/v1")
        os.environ["SYNLOVE_CORE_API_KEY"] = "fixture"

    def test_role_settings_round_trip_and_invalid_input(self):
        """默认两角色 low；分别保存后同文件生效，非法角色和档位拒绝写入。"""
        controls = self.http.request_json("GET", "/core/reasoning")["controls"]
        self.assertEqual([row["value"] for row in controls], ["low", "low"])
        self.http.request_json("POST", "/core/reasoning", {"role": "worker", "value": "high"})
        self.http.request_json("POST", "/core/reasoning", {"role": "presenter", "value": "medium"})
        path = self.root / "config/agentReasoning.json"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {"presenter": "medium", "worker": "high"})
        for role, value in (("../secrets", "high"), ("worker", "unlimited")):
            with self.subTest(role=role, value=value):
                status, _ = self.http.request_response("POST", "/core/reasoning",
                    json.dumps({"role": role, "value": value}).encode(), accept_errors=True)
                self.assertEqual(status, 400)
        self.assertEqual([row["value"] for row in self.http.request_json(
            "GET", "/core/reasoning")["controls"]], ["medium", "high"])
        for _ in range(6):
            self.http.request_json("POST", "/core/reasoning", {"role": "worker", "value": "high"})
        self.assertEqual(len(list(path.parent.glob(path.name + ".bak-*"))), 5)

    def test_backup_names_remain_unique_when_clock_repeats(self):
        """固定备份时间戳时仍保留五份独立历史，避免连续保存覆盖旧版本。"""
        path = self.root / "config/agentReasoning.json"
        with patch("coreService.CoreSettingsStore.time.time_ns", return_value=123456):
            for value in ("low", "medium", "high", "xhigh", "max", "low", "medium"):
                self.http.request_json("POST", "/core/reasoning", {"role": "worker", "value": value})
        self.assertEqual(len(list(path.parent.glob(path.name + ".bak-*"))), 5)

    @unittest.skipUnless(shutil.which("node"), "本机缺少 Node")
    def test_console_business_endpoint_reads_and_writes_core(self):
        """控制台所用 HTTP 客户端真实读取 Core 控件并写入运行时配置。"""
        root = Path(__file__).resolve().parents[1]
        config = self.root / "ServiceConfig.json"
        data = json.loads(config.read_text(encoding="utf-8"))
        data["services"]["core"]["baseURL"] = self.http.base
        config.write_text(json.dumps(data), encoding="utf-8")
        script = """import { DashboardStore } from './console/dashboard/DashboardStore.mjs';
          import { ServiceCatalogProjection } from './console/ServiceCatalogProjection.mjs';
          const store = new DashboardStore({ project: process.argv[1], env: process.env });
          store.set_directory({services:{core:new ServiceCatalogProjection(process.argv[1]).service('core')}});
          const client = store.endpoint('core').client;
          const before = await client.request('GET', '/core/reasoning');
          const saved = await client.request('POST', '/core/reasoning', { role: 'worker', value: 'high' });
          console.log(JSON.stringify({ before: before.controls.map(x => x.value), saved }));"""
        result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script,
                                 str(self.root)], cwd=root, capture_output=True, text=True,
                                encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["before"], ["low", "low"])
        self.assertEqual(json.loads((self.root / "config/agentReasoning.json").read_text(
            encoding="utf-8"))["worker"], "high")

    def test_corrupt_file_and_missing_auth_do_not_overwrite(self):
        """损坏配置与未授权请求均拒绝写入，保留原文件供排查。"""
        path = self.root / "config/agentReasoning.json"
        path.parent.mkdir()
        path.write_text("{invalid", encoding="utf-8")
        status, _ = self.http.request_response("POST", "/core/reasoning",
            b'{"role":"worker","value":"high"}', accept_errors=True)
        self.assertEqual(status, 400)
        status, _ = self.http.request_response("GET", "/core/reasoning", token="wrong", accept_errors=True)
        self.assertEqual(status, 401)
        self.assertEqual(path.read_text(encoding="utf-8"), "{invalid")
