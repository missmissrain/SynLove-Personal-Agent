"""功能：验证人格提示词由 Core HTTP 独占读写。
实现：临时提示词、真实回环宿主和 Node 控制台客户端，不碰生产人格。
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


class CorePersonaApiTests(unittest.TestCase):
    """验证主子提示词及固定协议的独立性。"""

    def setUp(self):
        """无参数；启动隔离 Core 并准备带 CRLF 的真实提示词文件。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        config = self.root / "config"
        prompts = self.root / "prompts"
        config.mkdir()
        prompts.mkdir()
        self.main_path = config / "weixinDoubaoProfile.patch.yml"
        self.main_path.write_bytes(b"system-prompt:\r\n    personaPrefix: |\r\n      " +
            "原主人格\r\n\r\n      第二段\r\n".encode() +
            "    personaSuffix: |\r\n      固定后缀\r\nother: keep\r\n".encode())
        self.worker_path = prompts / "TaskExecution.md"
        self.worker_path.write_text("原执行人格", encoding="utf-8")
        (prompts / "WorkerProtocol.md").write_text("固定协议，不可修改", encoding="utf-8")
        cfg = config / "serviceConfig.json"
        cfg.write_text(json.dumps({"version": 1, "services": {"core": {
            "baseURL": "http://127.0.0.1:1/v1", "management": "external",
            "timeoutSeconds": 5, "apiKeyEnv": "CORE_PERSONA_TEST_KEY"}}}),
            encoding="utf-8")
        env = patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(cfg), "CORE_PERSONA_TEST_KEY": "fixture"})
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
        data = json.loads(cfg.read_text(encoding="utf-8"))
        data["services"]["core"]["baseURL"] = self.http.base
        cfg.write_text(json.dumps(data), encoding="utf-8")

    def test_two_roles_keep_other_yaml_and_protocol(self):
        """主子保存各改自己的源文件，保留 YAML 后缀、换行和固定协议。"""
        self.assertEqual(self.http.request_json("GET", "/core/persona")["text"], "原主人格\n\n第二段")
        self.http.request_json("POST", "/core/persona", {"role": "worker", "text": "执行者：按事实说明。"})
        self.http.request_json("POST", "/core/persona", {"text": "欣爱：你好呀。\n\n严肃时认真。"})
        self.assertEqual(self.http.request_json("GET", "/core/persona")["text"], "欣爱：你好呀。\n\n严肃时认真。")
        self.assertEqual(self.http.request_json("GET", "/core/persona?role=worker")["text"], "执行者：按事实说明。")
        self.assertIn("    personaSuffix: |\r\n      固定后缀\r\nother: keep",
                      self.main_path.read_bytes().decode())
        self.assertEqual((self.root / "prompts/WorkerProtocol.md").read_text(encoding="utf-8"), "固定协议，不可修改")
        self.assertEqual(len(list(self.main_path.parent.glob(self.main_path.name + ".bak-*"))), 1)
        self.assertEqual(len(list(self.worker_path.parent.glob(self.worker_path.name + ".bak-*"))), 1)
        self.assertEqual(list(self.worker_path.parent.glob("*.tmp")), [])

    def test_invalid_requests_leave_sources_intact(self):
        """未知角色、空值、超长正文和缺失块都明确失败且不修改文件。"""
        original = self.main_path.read_bytes()
        for body in ({"role": "../../secrets", "text": "不能写入"},
                     {"role": "worker", "text": " "}, {"role": "worker", "text": "中" * 90000}):
            status, _ = self.http.request_response("POST", "/core/persona",
                json.dumps(body).encode(), accept_errors=True)
            self.assertEqual(status, 400)
        self.assertEqual(self.main_path.read_bytes(), original)
        self.main_path.write_text("other: keep\n", encoding="utf-8")
        status, _ = self.http.request_response("POST", "/core/persona",
            json.dumps({"text": "新正文"}).encode(), accept_errors=True)
        self.assertEqual(status, 400)
        self.assertEqual(self.main_path.read_text(encoding="utf-8"), "other: keep\n")

    @unittest.skipUnless(shutil.which("node"), "本机缺少 Node")
    def test_console_client_uses_real_core_api(self):
        """控制台 HTTP 客户端跨语言读取和写入 Core 人格。"""
        root = Path(__file__).resolve().parents[1]
        script = """import { DashboardStore } from './console/dashboard/DashboardStore.mjs';
          import { ServiceCatalogProjection } from './console/ServiceCatalogProjection.mjs';
          const store = new DashboardStore({ project: process.argv[1], env: process.env });
          store.set_directory({services:{core:new ServiceCatalogProjection(process.argv[1]).service('core')}});
          const client = store.endpoint('core').client;
          const before = await client.request('GET', '/core/persona?role=worker');
          const saved = await client.request('POST', '/core/persona', { role: 'worker', text: '跨语言测试' });
          console.log(JSON.stringify({ before: before.text, saved }));"""
        result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script,
                                 str(self.root)], cwd=root, capture_output=True, text=True,
                                encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["before"], "原执行人格")
        self.assertEqual(self.worker_path.read_text(encoding="utf-8"), "跨语言测试")

    @unittest.skipUnless(shutil.which("node"), "本机缺少 Node")
    def test_migration_tool_uses_core_and_keeps_template(self):
        """迁移工具经真实 Core 保存主人格，模板仍在项目根独立备份。"""
        old = "你是欣爱。\n\n## 用技能\n调用 skill。\n\n## 回复节奏\n认真回应。\n"
        self.main_path.write_text("system-prompt:\n    personaPrefix: |\n" +
                                  "".join("      " + row + "\n" if row else "\n" for row in old.split("\n")[:-1]) +
                                  "    personaSuffix: |\n      固定协议\n", encoding="utf-8")
        template = self.root / "prompts/XinAi.md"
        template.write_text(old, encoding="utf-8")
        root = Path(__file__).resolve().parents[1]
        script = """import { SeparatePersonaPrompts } from './tools/SeparatePersonaPrompts.mjs';
          const tool = new SeparatePersonaPrompts(process.argv[1]);
          const preview = await tool.migrate_prompts(false);
          const applied = await tool.migrate_prompts(true);
          console.log(JSON.stringify({ preview, applied }));"""
        result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script,
                                 str(self.root)], cwd=root, capture_output=True, text=True,
                                encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(all(item["changed"] for item in report["preview"]))
        self.assertTrue(all(item["applied"] for item in report["applied"]))
        self.assertIn("认真回应", self.http.request_json("GET", "/core/persona")["text"])
        self.assertNotIn("调用 skill", self.http.request_json("GET", "/core/persona")["text"])
        self.assertIn("固定协议", self.main_path.read_text(encoding="utf-8"))
        self.assertEqual(len(list(template.parent.glob(template.name + ".bak-*"))), 1)
