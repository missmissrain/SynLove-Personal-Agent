"""功能：验证模型服务唯一路由与脱敏快照。
实现：使用假 ServiceCatalog，不访问真实模型、网络或凭据文件。
注册参数：无。
"""
import unittest
from unittest.mock import Mock, patch

from services.ModelHub import ModelHub


class ModelHubTests(unittest.TestCase):
    """覆盖 LLM/TTS/ASR 的服务解析、客户端工厂和未知路由拒绝。"""

    def setUp(self):
        """无参数；建立包含三种模型服务的隔离目录替身。"""
        self.registry = Mock()
        self.registry.get_service.side_effect = lambda name: {
            "baseURL": "http://127.0.0.1:1/v1", "model": name + "-model",
            "management": "external", "provider": "fixture", "apiKeyEnv": "SECRET",
            "apiKey": "should-not-appear",
        }
        self.hub = ModelHub(self.registry)

    def test_all_model_routes_share_catalog_and_client(self):
        """三个模型入口均从同一目录读取并交给统一客户端。"""
        client = self.hub.client("llm")
        self.assertEqual(client.config["model"], "llm-model")
        self.assertEqual(self.hub.client("tts").config["model"], "tts-model")
        self.assertEqual(self.hub.client("asr").config["model"], "asr-model")
        self.assertEqual(self.registry.get_service.call_count, 3)

    def test_client_override_is_request_scoped(self):
        """本次请求的模型覆盖只进入新客户端，不修改统一目录配置。"""
        client = self.hub.client("asr", {"model": "temporary-model"})
        self.assertEqual(client.config["model"], "temporary-model")
        self.assertEqual(self.hub.client("asr").config["model"], "asr-model")

    def test_snapshot_is_redacted_and_unknown_is_rejected(self):
        """快照不含地址/密钥，未知服务不会绕过模型目录。"""
        snapshot = self.hub.snapshot()
        self.assertNotIn("baseURL", str(snapshot))
        self.assertNotIn("should-not-appear", str(snapshot))
        with self.assertRaises(ValueError):
            self.hub.service("memory")

    def test_external_model_keeps_deployment_managed_lifecycle(self):
        """external 模型由部署方持有，业务请求不触发本机或 ModelHub 加载。"""
        manager_config = {"baseURL": "http://127.0.0.1:8810", "timeoutSeconds": 30}
        self.registry.get_service.side_effect = lambda name: manager_config if name == "modelhub" else {
            "baseURL": "http://127.0.0.1:1/v1", "model": name + "-model",
            "management": "external", "provider": "fixture", "apiKeyEnv": "SECRET"}
        gateway = Mock()
        gateway.load.return_value = {"ok": True, "model": "asr"}
        hub = ModelHub(self.registry)
        with patch.object(hub, "manager", return_value=gateway):
            result = hub.ensure_service("asr")
        self.assertEqual(result, {"ok": True, "state": "external"})
        gateway.load.assert_not_called()
        self.registry.get_service.assert_called_once_with("asr")

    def test_disabled_model_rejects_prepare_without_manager(self):
        """无参数；禁用模型显式失败且不向管理端口提交加载。"""
        self.registry.get_service.side_effect = lambda name: {"management": "disabled"}
        with patch.object(self.hub, "manager") as manager:
            with self.assertRaisesRegex(RuntimeError, "禁用"):
                self.hub.ensure_service("asr")
        manager.assert_not_called()

    def test_unmanaged_embedded_config_does_not_guess_process(self):
        """只有模型参数的嵌入调用方不应猜测本机进程或 8810 地址。"""
        registry = Mock()
        registry.get_service.side_effect = lambda name: {"name": name, "dialect": "breeze"}
        result = ModelHub(registry).ensure_service("asr")
        self.assertEqual(result["state"], "unmanaged")

    def test_managed_model_also_uses_independent_manager(self):
        """managed 模型也只能向独立 ModelHub 请求，不启动业务进程中的旧生命周期。"""
        self.registry.get_service.side_effect = lambda name: (
            {"baseURL": "http://127.0.0.1:8810"} if name == "modelhub" else
            {"baseURL": "http://127.0.0.1:8081", "management": "managed"})
        gateway = Mock()
        gateway.load.return_value = {"ok": True, "model": "asr"}
        with patch.object(self.hub, "manager", return_value=gateway):
            self.assertTrue(self.hub.ensure_service("asr")["ok"])
        gateway.load.assert_called_once_with("asr")

    def test_missing_modelhub_registration_fails_explicitly(self):
        """模型管理地址缺失时直接失败，不能在业务进程补拉本机模型。"""
        self.registry.get_service.side_effect = lambda name: (
            {} if name == "modelhub" else {"management": "managed"})
        with self.assertRaisesRegex(RuntimeError, "modelhub.baseURL"):
            self.hub.ensure_service("asr")


if __name__ == "__main__":
    unittest.main()
