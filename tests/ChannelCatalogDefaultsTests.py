"""功能：验证三个通道发送器的默认端点统一读取 ServiceCatalog。
实现：使用临时 serviceConfig.json，不连接真实服务；注册参数无。
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from channels.QqSender import QqSender
from channels.VoiceInbound import VoiceInbound
from channels.VoiceSender import VoiceSender


class ChannelCatalogDefaultsTests(unittest.TestCase):
    """验证通道默认构造不再复制服务端口。"""

    def test_default_endpoints_come_from_catalog(self):
        """临时目录登记自定义端点，三个发送器均应使用目录值。"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "serviceConfig.json"
            path.write_text(json.dumps({"version": 1, "services": {
                "channels": {"voiceBaseURL": "http://127.0.0.1:18812",
                              "qqAdminURL": "http://127.0.0.1:18803",
                              "terminalAdminURL": "http://127.0.0.1:18864"}
            }}), encoding="utf-8")
            with patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(path)}):
                self.assertEqual(VoiceSender().base_url, "http://127.0.0.1:18812")
                self.assertEqual(VoiceInbound().base_url, "http://127.0.0.1:18812")
                sender = QqSender()
                self.assertEqual(sender.admin_url, "http://127.0.0.1:18803")
                self.assertIsNone(sender.notifications)

    def test_missing_channel_endpoints_fail_explicitly(self):
        """无参数；服务目录缺少管理端点时拒绝悄悄使用内置端口。"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "serviceConfig.json"
            path.write_text(json.dumps({"version": 1, "services": {"channels": {
                "voiceBaseURL": "", "qqAdminURL": ""}}}), encoding="utf-8")
            with patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(path)}):
                with self.assertRaisesRegex(ValueError, "voiceBaseURL"):
                    VoiceSender()
                with self.assertRaisesRegex(ValueError, "voiceBaseURL"):
                    VoiceInbound()
                with self.assertRaisesRegex(ValueError, "qqAdminURL"):
                    QqSender()


if __name__ == "__main__":
    unittest.main()
