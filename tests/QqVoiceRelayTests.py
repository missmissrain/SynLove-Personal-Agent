"""功能：验证 QQ 语音上传适配器返回统一 Channels 回执。

实现：真实Node管道与回环HTTP上传，不访问QQ平台。
注册参数：无。
"""

import unittest
from QqProtocolFixture import QqProtocolFixture
import base64


class QqVoiceRelayTests(unittest.TestCase):
    """QQ 语音 Channels 适配器回归。"""

    def test_voice_upload_returns_delivered_receipt(self):
        """验证上传和发送均成功时返回可被 NotificationRelay 识别的回执。"""
        from channels.QqVoiceSender import QqVoiceSender
        with QqProtocolFixture([(200, {"id": "message-id"})]) as fixture:
            audio = fixture.root / "voice.mp3"
            audio.write_bytes(b"fixture-audio")
            result = QqVoiceSender(fixture.root).push(audio, "user")
            self.assertEqual(result, {"ok": True, "state": "delivered", "id": "message-id", "mode": "voice"})
            uploaded = next(row for row in fixture.requests if row[0].endswith("/files"))[1]
            self.assertEqual(uploaded["file_type"], 3)
            self.assertEqual(base64.b64decode(uploaded["file_data"]), b"fixture-audio")



if __name__ == "__main__":
    unittest.main()
