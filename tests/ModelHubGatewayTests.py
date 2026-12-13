"""功能：验证 personal-agent 通过统一网关调用独立 ModelHub 生命周期接口。
实现：注入 JSON 客户端替身，不访问真实 8810 或模型权重。
注册参数：无。
"""

import unittest
import hashlib
import copy
from unittest.mock import Mock

from services.ModelHubGateway import ModelHubGateway


class ModelHubGatewayTests(unittest.TestCase):
    """ModelHub 管理 API 的路径和参数契约。"""

    def setUp(self):
        """无参数；注入记录请求的客户端。"""
        self.client = Mock()
        self.gateway = ModelHubGateway(
            {"baseURL": "http://127.0.0.1:8810", "timeoutSeconds": 30},
            client_factory=lambda *args, **kwargs: self.client)

    def test_lifecycle_routes_use_modelhub(self):
        """健康、状态、加载、卸载和让位均走独立 ModelHub 路径。"""
        self.gateway.health()
        self.gateway.status()
        self.gateway.load("tts")
        self.gateway.unload("tts")
        self.gateway.release_peers("tts")
        calls = [call.args[:2] for call in self.client.request_json.call_args_list]
        self.assertEqual(calls, [
            ("GET", "/health"), ("GET", "/v1/gpu/status"),
            ("POST", "/v1/gpu/load"), ("POST", "/v1/gpu/unload"),
            ("POST", "/v1/gpu/release-peers")])

    def test_harness_bootstrap_uses_models_service(self):
        """启动配置由 Models 本机接口返回，不由 Core 读取模型定义文件。"""
        suffix = hashlib.sha256(b"fixture").hexdigest().upper()
        self.client.request_json.return_value = {"modelProxyProtocol": 1, "providers": {
            "fixture": {"baseURL": "/_model/fixture", "apiKeyEnv": "SYNLOVE_MODEL_PROXY_" + suffix,
                        "baseURLEnv": "SYNLOVE_MODEL_PROXY_BASE_" + suffix, "models": [{"id": "alpha"}]}},
            "defaultModel": {"provider": "fixture", "model": "alpha"}}
        value = self.gateway.harness_bootstrap()
        self.assertEqual(value["providers"]["fixture"]["baseURL"], "http://127.0.0.1:8810/_model/fixture")
        self.client.request_json.assert_called_once_with(
            "GET", "/v1/config/harness-bootstrap", limit=512 * 1024)

    def test_bootstrap_rejects_external_routes_keys_and_retired_proxy_refs(self):
        """拒绝旧明文凭据、外部路由及可删除代理自身引用的错误契约。"""
        self.test_harness_bootstrap_uses_models_service()
        original = copy.deepcopy(self.client.request_json.return_value)
        for field, value in (("baseURL", "https://external.example/v1"), ("apiKey", "fixture-key"),
                             ("apiKeyEnv", "LEGACY_PROVIDER_KEY")):
            config = copy.deepcopy(original)
            config["providers"]["fixture"][field] = value
            self.client.request_json.return_value = config
            with self.assertRaises(ValueError):
                self.gateway.harness_bootstrap()
        config = copy.deepcopy(original)
        config["retiredCredentialRefs"] = [config["providers"]["fixture"]["apiKeyEnv"]]
        self.client.request_json.return_value = config
        with self.assertRaises(ValueError):
            self.gateway.harness_bootstrap()
        self.client.request_json.return_value = {"providers": {}}
        with self.assertRaises(ValueError):
            self.gateway.harness_bootstrap()


if __name__ == "__main__":
    unittest.main()
