"""功能：验证网关→主动路由→通道→Facts与固定音色、播放复核真实闭环。
实现：真实随机端口HTTP、临时事实库；只替换模型和设备播放，不发真实QQ或音频。
注册参数：无。
"""
import concurrent.futures
import json
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import Mock, patch

from kernel.transport.HttpJson import JsonHttpClient
from voice.voiceGateway import VoiceGateway


class GatewayAudioRouteTests(unittest.TestCase):
    """检查决策只在主动服务，通道不读取偏好，模型准备后必须重新验证目标。"""

    def setUp(self):
        """无参数；组合真实路由宿主、通知宿主及Facts，所有根目录为临时目录。"""
        from ProactiveAudioRouteTests import ProactiveAudioRouteTests
        from NotificationIngressTests import NotificationIngressTests
        self.route = ProactiveAudioRouteTests()
        self.route.setUp()
        self.addCleanup(self.route.doCleanups)
        self.ingress = NotificationIngressTests()
        self.ingress.setUp()
        self.addCleanup(self.ingress.tearDown)
        self.route.routes.publisher = self.ingress.publisher
        self.root = self.ingress.root / 'voice'
        self.path = self.root / 'runtime/voice/test.wav'
        self.path.parent.mkdir(parents=True)
        self.pipeline = Mock()
        self.pipeline.process_reply.side_effect = self.synthesize
        self.terminal = Mock()
        self.terminal.play_audio.side_effect = lambda *args, **kwargs: {
            'remotePlaybackCompleted': args[4]()}
        initiative = Mock(root=self.root, terminal=self.terminal, relay=self.ingress.gateway.gateway.relay)
        self.gateway = VoiceGateway(port=0, pipeline=self.pipeline, token='fixture',
                                    proactive=self.route.client, initiative=initiative)
        servers = []

        def create(address, handler):
            """address/handler为网关监听参数；保留真实HTTP仅捕获随机端口以便关闭。"""
            server = ThreadingHTTPServer(address, handler)
            servers.append(server)
            return server

        with patch('voice.voiceGateway.ThreadingHTTPServer', side_effect=create):
            thread = threading.Thread(target=self.gateway.serve_forever, daemon=True)
            thread.start()
            deadline = time.monotonic() + 5
            while not servers and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.01)
        self.assertTrue(servers)
        server = servers[0]
        self.http = JsonHttpClient('http://127.0.0.1:%d' % server.server_port, token='fixture')

        def close():
            """无参数；只关闭本测试网关，之后清理通知与路由宿主。"""
            server.shutdown()
            thread.join(5)
            server.server_close()

        self.addCleanup(close)

    def synthesize(self, *_args, **_kwargs):
        """传入参数为真实合成调用；只生成可清理的假字节，不请求模型。"""
        self.path.write_bytes(b'offline-wave')
        return {'audioPath': str(self.path)}

    def test_gateway_preference_and_fixed_voice_playback_with_owner_revalidation(self):
        """旧URL保存指定目标，合成保留情绪且只在远端确认后成功；没有本地偏好副本。"""
        self.http.request_json('POST', '/v1/audio/route', {'action': 'set', 'target': 'b'})
        self.assertEqual(self.http.request_json('GET', '/v1/audio/route')['route']['target'], 'b')
        with patch.object(self.route.client.transport, 'request', wraps=self.route.client.transport.request) as rpc:
            value = self.http.request_json('POST', '/v1/audio/route',
                                           {'action': 'speak', 'text': '我在呢。', 'emotion': 'gentle'})
            self.assertEqual(value['state'], 'played')
            self.assertEqual(len(rpc.call_args_list), 2)
        self.assertEqual(self.pipeline.process_reply.call_args.args[0]['ttsEmotion'], 'gentle')
        self.assertEqual(self.terminal.play_audio.call_args.args[0], 'b')
        self.assertFalse(self.path.exists())
        self.assertFalse((self.root / 'runtime/voiceRouting/state.json').exists())

    def test_changed_preference_during_synthesis_cancels_playback(self):
        """合成中目标变化，真实第二次HTTP复核拒绝旧音频且记录失败，不转投新设备。"""
        self.route.client.audio_route({'action': 'set', 'target': 'b'})

        def change(*args, **kwargs):
            """args/kwargs为合成入参；模拟用户同时修改目标。"""
            result = self.synthesize(*args, **kwargs)
            self.route.client.audio_route({'action': 'set', 'target': 'a'})
            return result

        self.pipeline.process_reply.side_effect = change
        code, _ = self.http.request_response('POST', '/v1/audio/route',
            b'{"action":"speak","text":"hello"}', accept_errors=True)
        self.assertEqual(code, 503)
        self.assertEqual(self.terminal.play_audio.call_args.args[0], 'b')
        self.assertFalse(self.path.exists())
        self.assertIn('"state": "failed"', (self.root / 'runtime/voiceRouting/delivery.jsonl').read_text())

    def test_uncertain_target_uses_deduplicated_channels_notifications(self):
        """两端无私密输出，反复并发询问只产生一条真实持久通知，回复也走同一出口。"""
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            values = list(pool.map(lambda _: self.http.request_json('POST', '/v1/audio/route',
                {'action': 'resolve', 'askIfUncertain': True}), range(8)))
        self.assertEqual(sum(value['clarification']['asked'] for value in values), 1)
        self.assertEqual(len(self.ingress.client.pending()), 1)
        value = self.http.request_json('POST', '/v1/audio/route', {'action': 'speak', 'text': '稍后见。'})
        self.assertEqual(value['state'], 'textQueued')
        self.assertEqual(len(self.ingress.client.pending()), 2)
        self.pipeline.process_reply.assert_not_called()
        self.route.terminal.queue_text.assert_not_called()

    def test_unavailable_owner_and_invalid_requests_do_not_deliver(self):
        """非法请求400、错误令牌和Origin403；宿主停用503，没有本地推断或合成。"""
        for body in ([], {'action': 'speak', 'text': 'hello', 'voice': 'override'}):
            code, _ = self.http.request_response('POST', '/v1/audio/route', json.dumps(body).encode(), accept_errors=True)
            self.assertEqual(code, 400)
        for token, headers in (('wrong', {}), ('fixture', {'Origin': 'http://untrusted.invalid'})):
            code, _ = self.http.request_response('POST', '/v1/audio/route', b'{}', token=token, headers=headers, accept_errors=True)
            self.assertEqual(code, 403)
        self.route.client.transport.cfg['management'] = 'disabled'
        for method in ('GET', 'POST'):
            code, _ = self.http.request_response(method, '/v1/audio/route', b'{}' if method == 'POST' else None,
                                                 accept_errors=True)
            self.assertEqual(code, 503)
        self.pipeline.process_reply.assert_not_called()
        self.terminal.play_audio.assert_not_called()
