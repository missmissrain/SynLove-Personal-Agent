"""功能：验证服务目录端点仅由 Core HTTP 更新，控制台跨语言调用同一入口。
实现：临时目录与真实回环服务测试更新、拒绝和原子保留。
注册参数：无；测试服务使用随机端口和临时配置。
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


class CoreServiceEndpointApiTests(unittest.TestCase):
    """核实服务目录写入归 Core，拒绝越权服务和无效端口。"""

    def setUp(self):
        """无参数；复制完整目录并启动真实 Core HTTP。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "serviceConfig.json"
        source = Path(__file__).resolve().parents[1] / "config/serviceConfig.example.json"
        data = json.loads(source.read_text(encoding="utf-8-sig"))
        data["services"]["core"]["apiKeyEnv"] = "CORE_ENDPOINT_TEST_KEY"
        self.config.write_text(json.dumps(data), encoding="utf-8")
        env = patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(self.config),
                                   "CORE_ENDPOINT_TEST_KEY": "fixture"})
        env.start()
        self.addCleanup(env.stop)
        self.host = CoreServiceHost("core", ServiceCatalog(self.config), root=self.root)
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
        data["services"]["core"]["baseURL"] = self.http.base
        self.config.write_text(json.dumps(data), encoding="utf-8")

    def test_core_updates_only_selected_endpoints(self):
        """无参数；Core 只更新经查验的服务，保留其他目录字段和密钥引用规则。"""
        before = json.loads(self.config.read_text(encoding="utf-8"))
        value = self.http.request_json("POST", "/core/service-endpoints", {
            "mode": "remote", "host": "example.org", "protocol": "https", "results": [
                {"name": "tts", "available": True, "port": 7865},
                {"name": "asr", "available": False, "port": None}]})
        self.assertEqual(value, {"ok": True, "restartRequired": True})
        after = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(after["services"]["tts"]["baseURL"], "https://example.org:7865/v1")
        self.assertEqual(after["services"]["tts"]["management"], "external")
        self.assertEqual(after["services"]["tts"]["apiKeyRef"], "backendService")
        self.assertEqual(after["services"]["asr"], before["services"]["asr"])
        self.assertEqual(after["services"]["core"], before["services"]["core"])
        self.assertFalse(self.http.request_json("POST", "/core/service-endpoints", {
            "mode": "remote", "host": "example.org", "protocol": "https", "results": [
                {"name": "tts", "available": True, "port": 7865}]})["restartRequired"])

    def test_console_directory_projection_contains_bootstrap_fields(self):
        """无参数；Core 发布控制台所需端点字段，且不泄露实际密钥。"""
        value = self.http.request_json("GET", "/core/service-directory")
        self.assertEqual(value["service"], "core")
        self.assertEqual(value["protocol"], 1)
        self.assertEqual(value["services"]["core"]["webURL"],
                         self.host.registry.get_service("core")["webURL"])
        self.assertEqual(value["services"]["channels"]["weixinAdminURL"],
                         self.host.registry.get_service("channels")["weixinAdminURL"])
        self.assertNotIn("fixture", json.dumps(value))

    def test_invalid_batch_and_cross_origin_leave_file_intact(self):
        """无参数；越权服务、无效端口与跨源请求均不改配置。"""
        original = self.config.read_bytes()
        for rows in ([{"name": "core", "available": True, "port": 9999}],
                     [{"name": "tts", "available": True, "port": 0}],
                     [{"name": "tts", "available": "true", "port": 7862}],
                     [{"name": "asr", "available": True, "port": 8090},
                      {"name": "core", "available": True, "port": 9999}]):
            status, _ = self.http.request_response("POST", "/core/service-endpoints",
                json.dumps({"mode": "remote", "host": "example.org", "protocol": "http",
                            "results": rows}).encode(), accept_errors=True)
            self.assertEqual(status, 400)
            self.assertEqual(self.config.read_bytes(), original)
        status, _ = self.http.request_response("POST", "/core/service-endpoints",
            b"{}", headers={"Origin": "https://foreign.example"}, accept_errors=True)
        self.assertEqual(status, 403)
        self.assertEqual(self.config.read_bytes(), original)

    @unittest.skipUnless(shutil.which("node"), "本机缺少 Node")
    def test_console_calls_real_core_http(self):
        """无参数；Node 控制台把探测结果送到 Core，真实修改临时服务目录。"""
        root = Path(__file__).resolve().parents[1]
        script = """import {apply_backend_endpoints} from './console/server.mjs';
          console.log(await apply_backend_endpoints('remote','example.org',[
            {name:'asr',available:true,port:8090}],{},'https'));"""
        result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                                cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "true")
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(data["services"]["asr"]["baseURL"], "https://example.org:8090/v1")
