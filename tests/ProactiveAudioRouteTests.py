"""功能：真实HTTP验证音频路由决策归主动服务，偏好持久化与非法请求拒绝。
实现：临时Facts、假终端与真实策略；不访问摄像头、模型或真实通知。
注册参数：无。
"""
import json
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from kernel.transport.HttpJson import JsonHttpClient
from proactive.AudioRouteService import AudioRouteService


class ProactiveAudioRouteTests(unittest.TestCase):
    """检验客户端只通过宿主读写唯一设置，而非本地策略替身。"""

    def setUp(self):
        """无参数；复用隔离服务生命周期，把路由依赖换成真实策略和临时存储。"""
        from ProactiveListeningTests import ProactiveListeningTests
        self.fixture = ProactiveListeningTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root / 'proactive'
        path = self.root / 'config/audioRouting.json'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'devices': ['a', 'b']}), encoding='utf-8')
        self.terminal = self.fixture.terminal
        self.terminal.list_devices.return_value = [
            {'id': key, 'online': True, 'capabilities': ['screen.observe', 'audio.playback']}
            for key in ('a', 'b')]
        self.terminal.observe_device.return_value = {
            'sampledAt': time.time(), 'locked': False, 'idleSeconds': 0,
            'audio': {'sampledAt': time.time(), 'available': True}}
        (self.root / 'prompts').mkdir()
        (self.root / 'prompts/AudioRouteQuestion.txt').write_bytes(
            (Path(__file__).resolve().parents[1] / 'prompts/AudioRouteQuestion.txt').read_bytes())
        self.publisher = Mock()
        self.routes = AudioRouteService(self.root, self.terminal, self.publisher)
        self.fixture.runtime.routes = self.routes
        self.fixture.patch('proactive.AudioRouteService.facts_client', return_value=self.fixture.fact_client)
        self.client = self.fixture.client
        self.http = JsonHttpClient(self.fixture.base)

    def test_preferences_are_owned_and_shared_across_client_requests(self):
        """设置目标后新请求读取同一版本，清除后恢复自动；明确离线目标不转投其他设备。"""
        value = self.client.audio_route({'action': 'set', 'target': 'b'})
        self.assertEqual(value['route']['target'], 'b')
        revision = value['preference']['revision']
        self.assertEqual(self.client.audio_route({'action': 'status'})['preference']['revision'], revision)
        self.terminal.list_devices.return_value[1]['online'] = False
        value = self.client.audio_route({'action': 'resolve'})
        self.assertIsNone(value['route']['target'])
        self.assertEqual(value['route']['reason'], 'explicitTargetUnavailable')
        self.assertEqual(self.client.audio_route({'action': 'clear'})['preference']['mode'], 'auto')
        self.assertTrue((self.root / 'runtime/voiceRouting/state.json').exists())

    def test_status_is_read_only_and_request_shape_is_checked(self):
        """默认查询不写状态或发通知；非法动作、数组、开关类型、超长和Origin请求均拒绝。"""
        self.assertTrue(self.client.audio_route({'action': 'status'})['ok'])
        self.assertFalse(self.routes.store.path.exists())
        self.terminal.queue_text.assert_not_called()
        for body in ([], {'action': 'unknown'}, {'askIfUncertain': 1}):
            status, _ = self.http.request_response('POST', '/v1/audio/route', json.dumps(body).encode(),
                                                   accept_errors=True)
            self.assertEqual(status, 400)
        for raw, headers, expected in [(b' ' * 8193, {}, 400),
                (b'{}', {'Origin': 'http://untrusted.invalid'}, 403)]:
            status, _ = self.http.request_response('POST', '/v1/audio/route', raw, headers=headers, accept_errors=True)
            self.assertEqual(status, expected)

    def test_upstream_failure_is_explicit_without_device_fallback(self):
        """取证失败返回503，客户端不会本地重新推理或提交设备命令。"""
        self.terminal.list_devices.side_effect = RuntimeError('fixture unavailable')
        status, raw = self.http.request_response('POST', '/v1/audio/route', b'{}', accept_errors=True)
        self.assertEqual(status, 503)
        self.assertFalse(json.loads(raw)['ok'])
        self.terminal.enqueue.assert_not_called()

    def test_capture_status_preserves_bluetooth_playback_evidence(self):
        """无参数。采音状态加入同一快照，保留设备的蓝牙证据及采样时间。"""
        device = self.terminal.list_devices.return_value[0]
        device["capabilities"].append("audio.capture")
        self.terminal.observe_audio.return_value = {"state": "armed"}
        timestamp = time.time() - 2
        self.terminal.observe_device.return_value["audio"].update(
            bluetoothMediaOutput=True, sampledAt=timestamp)
        self.terminal.list_devices.return_value = [device]
        value = self.client.audio_route({"action": "resolve", "purpose": "initiative"})
        self.assertEqual(value["route"]["reason"], "headphoneOutput")
        self.assertEqual(value["route"]["target"], "a")
        audio = self.routes.read_snapshot()[3]["a"]["audio"]
        self.assertTrue(audio["listening"])
        self.assertEqual(audio["sampledAt"], timestamp)
