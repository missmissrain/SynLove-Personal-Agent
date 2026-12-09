"""功能：验证 QQ 语音上传适配器返回统一 Channels 回执。

实现：替换凭据、令牌和 HTTP 客户端，不访问 QQ 网络。
注册参数：无。
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class QqVoiceRelayTests(unittest.TestCase):
    """QQ 语音 Channels 适配器回归。"""

    def test_voice_upload_returns_delivered_receipt(self):
        """验证上传和发送均成功时返回可被 NotificationRelay 识别的回执。"""
        from channels.QqVoiceSender import QqVoiceSender
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audio = root / "voice.mp3"
            audio.write_bytes(b"fixture-audio")
            with patch("channels.QqVoiceSender.QqCredentials") as credentials, \
                    patch("channels.QqVoiceSender.OfficialQqSender.token_for", return_value="token"), \
                    patch("channels.QqVoiceSender.JsonHttpClient") as client:
                credentials.return_value.read.return_value = {"appId": "id", "clientSecret": "secret"}
                client.return_value.request_json.side_effect = [
                    {"file_info": "file-info"}, {"id": "message-id"}
                ]
                result = QqVoiceSender(root).push(audio, "user")
            self.assertEqual(result, {"ok": True, "state": "delivered", "id": "message-id", "mode": "voice"})


if __name__ == "__main__":
    unittest.main()
