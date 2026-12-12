"""功能：验证通道事实客户端使用所属项目根的 ServiceCatalog。

实现：临时配置构造微信与 QQ 通道，不访问真实 Facts 服务。
注册参数：无。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from channels.QqChannel import QqChannel
from channels.WeixinChannel import WeixinChannel


class ChannelFactsRootTests(unittest.TestCase):
    """通道根目录事实配置回归测试。"""

    def test_channels_use_root_catalog(self):
        """验证通道不再丢弃传入的项目根。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = root / "config"
            config.mkdir()
            (config / "serviceConfig.json").write_text(json.dumps({
                "version": 1,
                "services": {"facts": {"baseURL": "http://127.0.0.1:19082/v1",
                                         "management": "external", "timeoutSeconds": 3}},
            }), encoding="utf-8")
            with patch.dict(os.environ, {"SYNLOVE_FACTS_BASE_URL": "",
                                              "SYNLOVE_SERVICE_CONFIG": str(config / "serviceConfig.json")}):
                self.assertEqual(WeixinChannel(root).facts.transport.cfg["baseURL"],
                                 "http://127.0.0.1:19082")
                self.assertEqual(QqChannel(root).facts.transport.cfg["baseURL"],
                                 "http://127.0.0.1:19082")


if __name__ == "__main__":
    unittest.main()
