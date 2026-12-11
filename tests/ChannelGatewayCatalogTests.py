"""功能：验证跨语言通道网关地址由 ServiceCatalog 注入。

实现：构造临时服务目录并检查 Harness 子进程环境中的网关根地址。
注册参数：无。测试不连接真实通道、不发送消息。
"""

import json
import tempfile
import unittest
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog


class ChannelGatewayCatalogTests(unittest.TestCase):
    """通道网关环境注入回归测试。"""

    def test_gateway_url_is_projected_without_v1_suffix(self):
        """验证 TS 通道入口使用目录登记的根地址。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "serviceConfig.json"
            config.write_text(json.dumps({
                "version": 1,
                "services": {
                    "llm": {"baseURL": "http://127.0.0.1:8080/v1", "management": "external", "model": "fixture"},
                    "tts": {"baseURL": "http://127.0.0.1:7862/v1", "management": "external", "model": "fixture"},
                    "asr": {"baseURL": "http://127.0.0.1:8081/v1", "management": "external", "model": "fixture"},
                    "channels": {
                        "baseURL": "https://gateway.example/v1",
                        "management": "external",
                        "timeoutSeconds": 30,
                    },
                },
            }), encoding="utf-8")
            env = {}
            ServiceCatalog(config, root=root).apply_environment(env)
            self.assertEqual(env["DSH_CHANNEL_GATEWAY_URL"], "https://gateway.example")
            self.assertEqual(env["SYNLOVE_PRIMARY_AGENT_BASE_URL"], "http://127.0.0.1:8813/v1")
            self.assertEqual(env["SYNLOVE_PRIMARY_AGENT_PORT"], "8813")


if __name__ == "__main__":
    unittest.main()
