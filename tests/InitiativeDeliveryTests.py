"""功能：验证主动投递通过共享 QQ 出口并保留路由复核。
实现：假终端、事实与语音服务。注册参数：无，不访问真实终端或平台。
"""

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from channels.InitiativeExecutor import InitiativeExecutor
from channels.NotificationRelay import NotificationRelay
from channels.QqSender import QqSender
from proactive.ProactiveClient import ProactiveClient


class InitiativeDeliveryTests(unittest.TestCase):
    """验证主动投递 ID、失败回执和语音确认。"""

    def test_qq_reuses_original_id_and_expiry(self):
        """无参数；共享发送器须沿用动作 ID 和期限，拒绝回执不能报成已排队。"""
        with tempfile.TemporaryDirectory() as root:
            config = Path(root) / "config/channelTargets.json"
            config.parent.mkdir()
            config.write_text('{"qq":{"userOpenid":"owner"}}', encoding="utf-8")
            notifications = Mock()
            notifications.enqueue.side_effect = ["queued-id", RuntimeError("拒绝入队")]
            sender = QqSender(root=root, notifications=notifications)
            relay = NotificationRelay(root, senders={"qq": sender})
            executor = InitiativeExecutor(root, Mock(), relay, terminal=Mock(), proactive=Mock())
            expires = time.time() + 15
            ident = "a" * 32
            request = {"mode": "qq", "text": "测试通知", "ident": ident, "expiresAt": expires}
            self.assertEqual(executor.deliver(request), {"state": "textQueued", "channel": "qq"})
            notifications.enqueue.assert_called_once_with("测试通知", "screenInitiative:" + ident)
            with self.assertRaisesRegex(RuntimeError, "RuntimeError"):
                executor.deliver(request)

    def test_voice_requires_playback_confirmation(self):
        """无参数；终端缺少播完回执时不能声称已播放，临时音频仍会回收。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "runtime/voice/test.wav"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"fake-wave")
            pipeline = Mock()
            pipeline.process_reply.return_value = {"audioPath": str(path)}
            terminal = Mock()
            terminal.play_audio.return_value = {}
            proactive = Mock()
            route = {"mode": "tts", "target": "desktop", "revision": 1}
            proactive.activation_route.return_value = route
            executor = InitiativeExecutor(root, pipeline, Mock(), terminal=terminal, proactive=proactive)
            with self.assertRaisesRegex(RuntimeError, "未确认播完"):
                executor.deliver({"mode": "tts", "text": "测试通知", "ident": "a" * 32,
                                  "expiresAt": time.time() + 15, "route": route, "deviceId": "source"})
            self.assertTrue(terminal.play_audio.call_args.args[4]())
            proactive.activation_route.assert_called_once_with("source")
            self.assertFalse(path.exists())

    def test_proactive_lookup_uses_owner_endpoint(self):
        """无参数；激活与路由只向主动服务查询，传递原观察设备。"""
        proactive = ProactiveClient(config={"baseURL": "http://127.0.0.1:1/v1", "timeoutSeconds": 3})
        proactive.transport = Mock()
        proactive.transport.request.side_effect = [b'{"value":{"state":"ready"}}', b'{"value":{"target":"desk"}}']
        self.assertEqual(proactive.activation(), {"state": "ready"})
        self.assertEqual(proactive.activation_route("source"), {"target": "desk"})
        proactive.transport.request.assert_called_with("POST", "/activation/route", b'{"deviceId": "source"}')
