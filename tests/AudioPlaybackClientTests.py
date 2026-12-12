"""功能：验证主动语音默认终端客户端能完成真实指令协议。
实现：使用假终端网关记录 begin/write/play，并在播放前变更路由以验证阻断。
注册参数：无；不启动服务、不播放真实音频。
"""
import time
import unittest
from unittest.mock import Mock

from kernel.terminal.AudioPlaybackClient import AudioPlaybackClient


class AudioPlaybackClientTests(unittest.TestCase):
    """核查通道到终端网关的完整分块与播放回执。"""

    def test_confirmed_playback_and_stale_route_rejection(self):
        """无参数；分块后仅在路由仍有效且设备报告 played 时确认完成。"""
        gateway = Mock()
        keys = {}

        def enqueue(device, kind, params, **meta):
            """device/kind/params/meta 为终端指令；记录阶段并返回稳定 ID。"""
            keys[meta["id"]] = params["action"]
            return meta["id"]

        def command_result(key):
            """key 为已记录指令；模拟终端真实回执。"""
            state = "played" if keys[key] == "play" else "accepted"
            return {"state": "done", "result": {"ok": True, "state": state}}

        gateway.enqueue.side_effect = enqueue
        gateway.command_result.side_effect = command_result
        client = AudioPlaybackClient(".", gateway=gateway)
        raw = b"RIFF" + b"a" * 20000
        ident = "a" * 32
        result = client.play_audio("desktop", ident, raw, time.time() + 30, lambda: True)
        self.assertEqual(result, {"playbackDeviceId": "desktop", "remotePlaybackCompleted": True})
        actions = [call.args[2]["action"] for call in gateway.enqueue.call_args_list]
        self.assertEqual(actions, ["begin", "write", "write", "play"])
        gateway.reset_mock()
        keys.clear()
        with self.assertRaisesRegex(TimeoutError, "状态改变"):
            client.play_audio("desktop", "b" * 32, raw, time.time() + 30, lambda: False)
        self.assertNotIn("play", [call.args[2]["action"] for call in gateway.enqueue.call_args_list])
