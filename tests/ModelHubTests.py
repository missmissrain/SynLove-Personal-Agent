"""功能：验证模型服务唯一路由与脱敏快照。
实现：使用假 ServiceCatalog，不访问真实模型、网络或凭据文件。
注册参数：无。
"""
import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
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

    def test_llm_failover_uses_registered_order(self):
        """主路由失败时按 modelConfig.failover 顺序尝试下一条，业务不自行读配置。"""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "modelConfig.json"
            config.write_text(json.dumps({
                "providers": {
                    "primary": {"baseURL": "http://primary/v1", "api": "openai-completions",
                                 "apiKeyEnv": "PRIMARY_KEY"},
                    "backup": {"baseURL": "http://backup/v1", "api": "openai-completions",
                                "apiKeyEnv": "BACKUP_KEY"}},
                "failover": {"enabled": True, "order": [{"provider": "backup", "model": "backup-model"}]},
            }), encoding="utf-8")
            self.registry.root = root
            self.registry.get_service.side_effect = None
            self.registry.get_service.return_value = {
                "baseURL": "http://primary/v1", "model": "primary-model", "management": "external",
                "provider": "primary", "apiKeyEnv": "PRIMARY_KEY"}
            calls = []

            class Client:
                def __init__(self, cfg):
                    self.config = cfg

                def chat(self, _payload):
                    calls.append(self.config["model"])
                    if self.config["model"] == "primary-model":
                        raise RuntimeError("primary down")
                    return {"choices": [{"message": {"content": "backup"}}]}

            with patch.dict("os.environ", {"SYNLOVE_MODEL_CONFIG_DIR": str(root)}):
                hub = ModelHub(self.registry, client_factory=Client)
                self.assertEqual(hub.chat({"messages": []})["choices"][0]["message"]["content"], "backup")
            self.assertEqual(calls, ["primary-model", "backup-model"])

    def test_external_model_uses_independent_manager(self):
        """external 模型准备必须调用 8810 管理网关，不再直接启动本机进程。"""
        manager_config = {"baseURL": "http://127.0.0.1:8810", "timeoutSeconds": 30}
        self.registry.get_service.side_effect = lambda name: manager_config if name == "modelhub" else {
            "baseURL": "http://127.0.0.1:1/v1", "model": name + "-model",
            "management": "external", "provider": "fixture", "apiKeyEnv": "SECRET"}
        gateway = Mock()
        gateway.load.return_value = {"ok": True, "model": "asr"}
        hub = ModelHub(self.registry)
        with patch.object(hub, "manager", return_value=gateway):
            result = hub.ensure_service("asr")
        self.assertTrue(result["ok"])
        gateway.load.assert_called_once_with("asr")

    def test_unmanaged_embedded_config_does_not_guess_process(self):
        """只有模型参数的嵌入调用方不应猜测本机进程或 8810 地址。"""
        registry = Mock()
        registry.get_service.side_effect = lambda name: {"name": name, "dialect": "breeze"}
        result = ModelHub(registry).ensure_service("asr")
        self.assertEqual(result["state"], "unmanaged")


if __name__ == "__main__":
    unittest.main()
