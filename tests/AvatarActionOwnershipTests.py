"""功能：验证动作清单、选择和状态只由 Proactive 持有。
实现：临时动作资源、真实主动服务 HTTP、控制台 Node 客户端与状态重载。
注册参数：无；所有持久状态仅写临时根目录。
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
from unittest.mock import Mock, patch
from kernel.transport.HttpJson import JsonHttpClient
from proactive.AvatarActionRegistry import AvatarActionRegistry
from proactive.ProactiveService import ProactiveService


class AvatarActionOwnershipTests(unittest.TestCase):
    def setUp(self):
        """无参数；启动不发通知的隔离主动服务并加载真实 23 动作清单。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "proactive").mkdir()
        source = Path(__file__).resolve().parents[1] / "proactive/ActionManifest.json"
        shutil.copy2(source, self.root / "proactive/ActionManifest.json")
        cfg = self.root / "serviceConfig.json"
        cfg.write_text(json.dumps({"version": 1, "services": {"proactive": {
            "baseURL": "http://127.0.0.1:1/v1", "management": "external", "timeoutSeconds": 5}}}),
            encoding="utf-8")
        env = patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(cfg)})
        env.start()
        self.addCleanup(env.stop)
        self.service = ProactiveService(self.root, "127.0.0.1", 0,
            plugins=Mock(run_once=Mock(return_value={})), presence=Mock(), activation=Mock())
        thread = threading.Thread(target=self.service.serve_forever, daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        while self.service.server is None and thread.is_alive() and time.monotonic() < deadline: time.sleep(.01)
        self.assertIsNotNone(self.service.server)
        self.addCleanup(lambda: (self.service.stop(), thread.join(5)))
        self.http = JsonHttpClient("http://127.0.0.1:%d/v1" % self.service.server.server_port)
        data = json.loads(cfg.read_text(encoding="utf-8"))
        data["services"]["proactive"]["baseURL"] = self.http.base
        cfg.write_text(json.dumps(data), encoding="utf-8")

    def test_explicit_rule_and_restart_use_same_state(self):
        """明确动作与语义规则通过 HTTP 生效，编号连续且重载后不丢失。"""
        first = self.http.request_json("GET", "/avatar/actions")
        self.assertEqual(len(first["actions"]), 23)
        self.assertEqual(first["current"]["requestId"], 0)
        chosen = self.http.request_json("POST", "/avatar/action", {"action": "伸手安慰"})
        self.assertEqual((chosen["action"], chosen["requestId"]), ("伸手安慰", 1))
        rule = self.http.request_json("POST", "/avatar/action", {"text": "我有点困惑"})
        self.assertEqual((rule["action"], rule["requestId"]), ("摊开单手困惑", 2))
        self.assertEqual(AvatarActionRegistry(self.root).snapshot()["current"]["requestId"], 2)
        self.assertFalse((self.root / "console/public/Avatar/config/ActionManifest.json").exists())

    def test_invalid_request_does_not_change_state(self):
        """非对象与非法浏览器来源拒绝，动作编号不增加。"""
        status, _ = self.http.request_response("POST", "/avatar/action", b'[]', accept_errors=True)
        self.assertEqual(status, 400)
        status, _ = self.http.request_response("POST", "/avatar/action", b'{}',
                                               headers={"Origin": "http://untrusted.test"}, accept_errors=True)
        self.assertEqual(status, 403)
        self.assertEqual(self.http.request_json("GET", "/avatar/actions")["current"]["requestId"], 0)

    @unittest.skipUnless(shutil.which("node"), "本机缺少 Node")
    def test_console_client_uses_proactive_http(self):
        """控制台通过统一目录客户端调用 Proactive，动作状态随请求刷新。"""
        root = Path(__file__).resolve().parents[1]
        script = """import { DashboardStore } from './console/dashboard/DashboardStore.mjs';
          import { readFileSync } from 'node:fs';
          import { ActionVideoAvatarRenderer } from './console/public/Avatar/ActionVideoAvatarRenderer.js';
          const store = new DashboardStore({ project: process.argv[1], env: process.env });
          store.set_directory(JSON.parse(readFileSync(process.env.SYNLOVE_SERVICE_CONFIG, 'utf8')));
          const client = store.endpoint('proactive').client;
          const before = await client.request('GET', '/avatar/actions');
          const realFetch = globalThis.fetch;
          globalThis.fetch = async () => ({ok:true,json:async()=>before});
          const renderer = Object.create(ActionVideoAvatarRenderer.prototype);
          await renderer.load_manifest();
          globalThis.fetch = realFetch;
          const chosen = await client.request('POST', '/avatar/action', {action:'侧耳倾听'});
          console.log(JSON.stringify({count: renderer.index.size, chosen}));"""
        result = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script, str(self.root)],
                                cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["count"], 23)
        self.assertEqual(report["chosen"]["action"], "侧耳倾听")
