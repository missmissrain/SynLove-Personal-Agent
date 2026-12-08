"""功能：验证预演入口从 ServiceCatalog 读取微信注入地址。

实现：使用临时服务目录和 HTTP 客户端替身，确认投递路径不维护独立端口。
注册参数：无；测试方法自行创建临时配置和客户端替身。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class RunRehearsalCatalogTests(unittest.TestCase):
    """预演投递的服务目录边界回归。"""

    def test_inject_uses_channels_catalog_url(self):
        """验证预演注入使用 Channels 目录中的微信管理地址。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = {
                "version": 1,
                "services": {
                    "channels": {
                        "baseURL": "http://127.0.0.1:18805/v1",
                        "management": "external",
                        "weixinAdminURL": "http://127.0.0.1:19081"
                    }
                }
            }
            (root / "config").mkdir()
            model_config = root / "models" / "config"
            model_config.mkdir(parents=True)
            (model_config / "serviceConfig.json").write_text(
                json.dumps(config), encoding="utf-8"
            )
            (root / "config" / "voiceConfig.json").write_text("{}", encoding="utf-8")
            from tools import RunRehearsal
            with patch.object(RunRehearsal, "ROOT", root), \
                 patch.dict(os.environ, {"SYNLOVE_MODEL_CONFIG_DIR": str(model_config)}), \
                 patch.object(RunRehearsal, "JsonHttpClient") as client:
                client.return_value.request_json.return_value = {}
                RunRehearsal.inject({}, "预演")
            self.assertEqual(client.call_args.args[0], "http://127.0.0.1:19081")
            request = client.return_value.request_json
            self.assertEqual(request.call_args.args[:2], ("POST", "/inject"))
            self.assertEqual(request.call_args.kwargs["limit"], 2 * 1024 * 1024)
            self.assertEqual(request.call_args.args[2]["text"], "预演")


if __name__ == "__main__":
    unittest.main()
