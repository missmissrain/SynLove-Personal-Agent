"""功能：验证统一插件服务的数据根、视频配置和外部调度失败语义。
实现：临时业务目录和注入式插件应用，不启动旧视频与抓取宿主。
注册参数：无；所有业务状态位于临时目录。
"""

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import JsonHttpClient
from pluginService.plugins.news.NewsSchedule import NewsSchedule
from pluginService.plugins.video.Plugin import Plugin as VideoPlugin
from kernel.storage.ArtifactStore import ArtifactStore
from pluginService.service.PluginScheduleService import PluginScheduleService
from pluginService.service.PluginService import PluginService


class PluginServiceRuntimeTests(unittest.TestCase):
    """统一插件服务保留原业务数据路径与投递可重试性。"""

    def test_configured_auth_without_credential_cannot_start(self):
        """无参数；配置要求令牌但环境缺少对应值时，宿主拒绝启动。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "services.json"
            path.write_text(json.dumps({"version": 1, "services": {"plugins": {
                "management": "external", "apiKeyEnv": "SYNLOVE_PLUGIN_TEST_MISSING_KEY"}}}),
                encoding="utf-8")
            with patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(path),
                                         "SYNLOVE_PLUGIN_TEST_MISSING_KEY": ""}):
                with self.assertRaisesRegex(ValueError, "缺少访问凭据"):
                    PluginService(root, port=0)
            self.assertFalse((root / "runtime").exists())

    def test_default_credential_name_does_not_require_authentication(self):
        """无参数；未显式登记鉴权的回环服务保留原有启动行为。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "services.json"
            path.write_text(json.dumps({"version": 1, "services": {"plugins": {
                "management": "external"}}}), encoding="utf-8")
            with patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(path),
                                         "SYNLOVE_PLUGINS_API_KEY": ""}):
                service = PluginService(root, port=0)
                try:
                    self.assertEqual(service.token, "")
                finally:
                    service.schedule.close()

    def test_real_http_health_mcp_and_shutdown(self):
        """无参数；真实插件服务同一实例提供健康、工具目录与受控停止。"""
        root = Path(__file__).resolve().parents[1]
        # 本测试验证 HTTP/MCP 生命周期；旧新闻计划迁移由独立测试覆盖，
        # 使用临时目录覆盖插件管理模式，避免本机用户的同名计划任务污染边界。
        with tempfile.TemporaryDirectory() as folder:
            config = json.loads((root / "config" / "serviceConfig.json").read_text(encoding="utf-8-sig"))
            config["services"]["plugins"]["management"] = "external"
            config_path = Path(folder) / "services.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            with patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(config_path)}):
                service = PluginService(root, port=0)
        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if service.server:
                    break
                time.sleep(0.01)
            self.assertIsNotNone(service.server)
            client = JsonHttpClient("http://127.0.0.1:%d" % service.server.server_port)
            health = client.request_json("GET", "/health")
            self.assertEqual(health["service"], "plugins")
            self.assertEqual(health["protocol"], 1)
            descriptor = client.request_json("GET", "/mcp")
            self.assertEqual(descriptor["service"], "plugins")
            self.assertIn("tools/list", descriptor["methods"])
            result = client.request_json("POST", "/mcp", {
                "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
            self.assertIn("result", result)
            self.assertTrue(result["result"]["tools"])
            self.assertTrue(client.request_json("POST", "/shutdown", {})["ok"])
        finally:
            if service.server:
                service.server.shutdown()
                service.server.server_close()
            thread.join(5)

    def test_video_data_root_and_config_are_explicit(self):
        """无参数；视频插件只使用注入的数据根、配置和附件库。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            files = ArtifactStore(root / "files")
            plugin = VideoPlugin(root, config={"artifactStore": files,
                                               "businessConfigPath": "videoDigest/config/videoDigest.json"})
            self.assertEqual(plugin.root, root)
            self.assertIs(plugin.files, files)
            self.assertEqual(plugin.config_path, "videoDigest/config/videoDigest.json")

    def test_failed_schedule_submission_keeps_day_retryable(self):
        """无参数；新闻领取提交失败后仍可重试，成功后当日只消费一次。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "services.json"
            config.write_text(json.dumps({"version": 1, "services": {"plugins": {
                "baseURL": "http://127.0.0.1:8830", "management": "external",
                "pluginData": {"reminders": {}, "news": {}}}}}), encoding="utf-8")
            app = Mock()
            schedule = NewsSchedule(root)
            def invoke(name, action, payload):
                """name/action/payload 为新闻计划动作；只有执行正文用模型替身。"""
                if action == "claim_due":
                    return {"key": schedule.claim_due()}
                if action == "confirm_enqueued":
                    schedule.confirm_enqueued(payload["key"])
                    return {"ok": True}
                return {"content": [{"type": "text", "text": "fixture"}]}
            app.invoke.side_effect = invoke
            service = PluginScheduleService(root, app)
            try:
                store = NewsSchedule(root)
                store.configure({"action": "set", "time": "00:00"}, None)
                with patch.object(service.pool, "submit", side_effect=RuntimeError("fixture reject")):
                    with self.assertRaisesRegex(RuntimeError, "fixture reject"):
                        service.tick("news")
                key = store.claim_due()
                self.assertIsNotNone(key)
                value = service.tick("news")
                self.assertTrue(value["ok"])
                self.assertEqual(value["key"], key)
                for _ in range(100):
                    if store.claim_due() is None:
                        break
                    time.sleep(0.01)
                self.assertIsNone(store.claim_due())
            finally:
                service.close()
