"""功能：验证语音网关通过主动服务监听接口，不再装配第二个推理器。
实现：三段真实HTTP加临时Facts，命令与模型替身；保留旧语音URL、鉴权与错误状态。
注册参数：无。
"""
import importlib.util
import json
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from kernel.transport.HttpJson import JsonHttpClient
from voice.voiceGateway import VoiceGateway


class GatewayListeningTests(unittest.TestCase):
    """真实网关与唯一主动控制器之间不保留推理回退。"""

    def setUp(self):
        """无参数；复用隔离主动宿主/Facts夹具，语音流水线不执行模型。"""
        from ProactiveListeningTests import ProactiveListeningTests
        self.fixture = ProactiveListeningTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        servers = []

        def create(address, handler):
            """address/handler为真实监听请求；捕获随机端口以便关闭，不替换HTTP协议。"""
            server = ThreadingHTTPServer(address, handler)
            servers.append(server)
            return server

        gateway = VoiceGateway(port=0, token='fixture', pipeline=Mock(), proactive=self.fixture.client)
        with patch('voice.voiceGateway.BoundedHttpServer', side_effect=create):
            thread = threading.Thread(target=gateway.serve_forever, daemon=True)
            thread.start()
            deadline = time.monotonic() + 5
            while not servers and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.01)
        self.assertTrue(servers)
        server = servers[0]
        self.http = JsonHttpClient('http://127.0.0.1:%d' % server.server_port, token='fixture')

        def close():
            """无参数；只停止本测试网关，随后夹具逆序关闭主动服务与Facts。"""
            server.shutdown()
            thread.join(5)
            server.server_close()

        self.addCleanup(close)

    def test_legacy_urls_use_single_upstream_call_and_shared_reasoner(self):
        """旧URL通过Proactive→Facts闭环；status响应已有presence，不再发第二次读取。"""
        client = self.fixture.client
        with patch.object(client, 'presence', wraps=client.presence) as presence, \
                patch.object(client.transport, 'request', wraps=client.transport.request) as requests:
            value = self.http.request_json('POST', '/v1/audio/listening', {'action': 'start'})
            self.assertEqual(value['target'], 'b')
            self.assertEqual(value['presence']['target'], 'b')
            value = self.http.request_json('GET', '/v1/audio/listening')
            self.assertTrue(value['armed'])
            self.assertEqual(value['current']['target'], 'b')
            presence.assert_not_called()
            value = self.http.request_json('GET', '/v1/presence')
            self.assertTrue(value['ok'])
            self.assertEqual(value['presence']['target'], 'b')
            presence.assert_called_once_with()
            self.assertEqual([call.args[:2] for call in requests.call_args_list],
                             [('POST', '/listening'), ('POST', '/listening'), ('GET', '/presence')])
        self.assertEqual(self.fixture.fact_client.listening()['target'], 'b')

    def test_offline_and_invalid_actions_are_explicit_without_local_fallback(self):
        """非法对象400；主动服务不可用时旧GET/POST都503，不执行本地监听命令。"""
        for body in ([], {'action': 'unknown'}):
            code, _ = self.http.request_response('POST', '/v1/audio/listening', json.dumps(body).encode(), accept_errors=True)
            self.assertEqual(code, 400)
        self.fixture.client.transport.cfg['management'] = 'disabled'
        for method, path in [('GET', '/v1/audio/listening'), ('GET', '/v1/presence'), ('POST', '/v1/audio/listening')]:
            code, data = self.http.request_response(method, path, b'{"action":"start"}' if method == 'POST' else None,
                                                    accept_errors=True)
            self.assertEqual(code, 503)
            self.assertFalse(json.loads(data)['ok'])
        self.fixture.terminal.enqueue.assert_not_called()

    def test_authentication_and_origin_checks_are_preserved(self):
        """错误令牌或浏览器Origin仍403，携带正文也不触发主动请求。"""
        for token, headers in (('wrong', {}), ('fixture', {'Origin': 'http://untrusted.invalid'})):
            code, _ = self.http.request_response('POST', '/v1/audio/listening', b'{}', token=token, headers=headers, accept_errors=True)
            self.assertEqual(code, 403)
        self.fixture.terminal.enqueue.assert_not_called()

    def test_real_entrypoint_wires_client_and_never_constructs_listener(self):
        """执行实际main装配；旧监听构造器若被调用立即失败，线程/发送器均替身。"""
        path = Path(__file__).resolve().parents[1] / 'scripts/runGatewayService.py'
        with TemporaryDirectory() as root, \
                patch('services.LogBus.bind', return_value=Mock()), \
                patch('services.LogBus.capture_stdio'), patch('services.LogBus.install_excepthook'), \
                patch('proactive.ListeningRouteService.ListeningRouteService', side_effect=AssertionError('duplicate listener')):
            spec = importlib.util.spec_from_file_location('GatewayListeningFixture', path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.ROOT = Path(root)
            module.load = lambda _name: {"host": "192.0.2.4", "port": 1}
            names = ['ProactiveClient', 'VoicePipeline', 'PrimaryAgentClient',
                     'ServiceCatalog', 'GatewayService', 'AgentBridge', 'InitiativeExecutor', 'VoiceGateway',
                     'VoiceInbound', 'NotificationPuller', 'QqSender', 'VoiceSender', 'WeixinSender', 'TestSender']
            contexts = [patch.object(module, name) for name in names]
            values = {}
            try:
                for name, context in zip(names, contexts):
                    values[name] = context.start()
                endpoint = {"host": "127.0.0.1", "port": 18805,
                            "voiceBaseURL": "http://127.0.0.1:18812",
                            "weixinAdminURL": "http://127.0.0.1:13081",
                            "qqAdminURL": "http://127.0.0.1:13083"}
                values["ServiceCatalog"].return_value.get_service.return_value = endpoint
                with patch.object(module.threading, 'Thread'):
                    module.main()
                values['ServiceCatalog'].return_value.get_service.assert_called_once_with("channels")
                self.assertEqual(values['GatewayService'].call_args.kwargs['host'], "127.0.0.1")
                self.assertEqual(values['GatewayService'].call_args.kwargs['port'], 18805)
                client = values['ProactiveClient'].return_value
                values['ProactiveClient'].assert_called_once_with(Path(root))
                self.assertIs(values['VoiceGateway'].call_args.kwargs['proactive'], client)
                self.assertIs(values['InitiativeExecutor'].call_args.kwargs['proactive'], client)
                self.assertNotIn('audio_router', values['VoiceGateway'].call_args.kwargs)
                self.assertNotIn('audio_router', values['InitiativeExecutor'].call_args.kwargs)
                self.assertFalse(hasattr(module, 'AudioRouteService'))
            finally:
                for context in reversed(contexts):
                    context.stop()
