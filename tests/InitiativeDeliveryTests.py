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
from facts.FactsClient import FactsClient


class InitiativeDeliveryTests(unittest.TestCase):
    """验证主动投递 ID、失败回执和语音确认。"""

    def test_qq_reuses_original_id_and_expiry(self):
        """无参数；共享发送器须沿用动作 ID 和期限，拒绝回执不能报成已排队。"""
        with tempfile.TemporaryDirectory() as root:
            sender = QqSender()
            sender.client = Mock()
            sender.client.request_json.side_effect = [{"ok": True}, {"ok": False}]
            relay = NotificationRelay(root, senders={"qq": sender})
            executor = InitiativeExecutor(root, Mock(), relay, terminal=Mock(), facts=Mock())
            expires = time.time() + 15
            ident = "a" * 32
            request = {"mode": "qq", "text": "测试通知", "ident": ident, "expiresAt": expires}
            self.assertEqual(executor.deliver(request), {"state": "textQueued", "channel": "qq"})
            sender.client.request_json.assert_called_once_with(
                "POST", "/v1/initiative/text", {"text": "测试通知", "id": ident, "expiresAt": expires})
            with self.assertRaisesRegex(RuntimeError, "投递被拒绝"):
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
            facts = Mock()
            route = {"mode": "tts", "target": "desktop", "revision": 1}
            facts.activation_route.return_value = route
            executor = InitiativeExecutor(root, pipeline, Mock(), terminal=terminal, facts=facts)
            with self.assertRaisesRegex(RuntimeError, "未确认播完"):
                executor.deliver({"mode": "tts", "text": "测试通知", "ident": "a" * 32,
                                  "expiresAt": time.time() + 15, "route": route, "deviceId": "source"})
            self.assertTrue(terminal.play_audio.call_args.args[4]())
            facts.activation_route.assert_called_once_with("source")
            self.assertFalse(path.exists())

    def test_facts_lookup_uses_existing_endpoint(self):
        """无参数；只通过事实客户端读取激活及路由接口，传递原观察设备。"""
        facts = FactsClient()
        facts.http = Mock()
        facts.http.request_json.side_effect = [{"value": {"state": "ready"}}, {"value": {"target": "desk"}}]
        self.assertEqual(facts.activation(), {"state": "ready"})
        self.assertEqual(facts.activation_route("source"), {"target": "desk"})
        facts.http.request_json.assert_called_with("POST", "/v1/facts/activation/route",
                                                   {"deviceId": "source"}, timeout=5)
