"""功能：验证监听控制经唯一主动宿主、统一推理器和Facts事实源。
实现：真实回环HTTP和临时事实文件，设备快照与命令出口替身，不采音、不运行模型。
注册参数：无。
"""
import concurrent.futures
import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

sys.path.append(os.environ.get('SYNLOVE_TEST_BACKEND_ROOT',
                str(Path(__file__).resolve().parents[2] / 'backend-service')))
from facts.FactsClient import FactsClient
from facts.FactsService import FactsService
from kernel.transport.HttpJson import JsonHttpClient
from proactive.PresenceRuntime import PresenceRuntime
from proactive.ProactiveClient import ProactiveClient
from proactive.ProactiveService import ProactiveService


class ProactiveListeningTests(unittest.TestCase):
    """路由规则仍真实执行，终端命令仅写入测试替身。"""

    def setUp(self):
        """无参数；建立两个假设备，规则偏向a而统一agent决策指定b。"""
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.patch('profilePresence.GraphProfileAdapter.GraphProfileAdapter._default_snapshot',
                   return_value={'nodes': [], 'edges': []})
        self.facts = FactsService(self.root / 'facts', port=0)
        self._start(self.facts)
        self.fact_client = FactsClient('http://127.0.0.1:%d' % self.facts.server.server_port)
        self.patch('proactive.ListeningRouteService.facts_client', return_value=self.fact_client)
        self.terminal = Mock()
        self.terminal.queue_command.return_value = 'fixture-command'
        now = time.time()
        devices = [{'id': name, 'online': True, 'capabilities': ['audio.capture', 'audio.playback']}
                   for name in ('a', 'b')]
        states = {name: {'sampledAt': now, 'locked': False, 'idleSeconds': 0 if name == 'a' else 600,
                  'audio': {'available': True, 'sampledAt': now, 'listening': False,
                            'bluetoothMediaOutput': name == 'a'}} for name in ('a', 'b')}
        routes = Mock()
        cfg = {'devices': ['a', 'b'], 'autoListeningMonitor': False}
        routes.load_config.return_value = cfg
        routes.read_snapshot.return_value = cfg, self.terminal, devices, states, {}
        routes.get_terminal.return_value = self.terminal
        self.patch('proactive.PresenceRuntime.AudioRouteService', return_value=routes)
        monitor = self.patch('proactive.PresenceRuntime.StateMonitor').return_value
        monitor.decision.return_value = {'target': 'b', 'confidence': .95, 'reason': 'agent-fixture'}
        self.runtime = PresenceRuntime(self.root / 'proactive', config={})
        iteration = Mock()
        iteration.status.return_value = {'jobs': []}
        self.service = ProactiveService(self.root / 'proactive', '127.0.0.1', 0,
            plugins=Mock(run_once=Mock(return_value={})), iteration=iteration,
            presence=self.runtime, activation=Mock())
        self._start(self.service)
        self.base = 'http://127.0.0.1:%d' % self.service.server.server_port
        self.client = ProactiveClient(config={'baseURL': self.base + '/v1', 'timeoutSeconds': 5,
                                               'management': 'external'})

    def patch(self, name, **kwargs):
        """name/kwargs为替换点及依赖；清理只恢复本测试创建的替身。"""
        context = patch(name, **kwargs)
        value = context.start()
        self.addCleanup(context.stop)
        return value

    def _start(self, service):
        """service为本测试HTTP宿主；等待监听并登记逆序关闭。"""
        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        while service.server is None and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertIsNotNone(service.server)

        def close():
            """无参数；仅关闭本测试HTTP循环及其运行时。"""
            service.server.shutdown()
            thread.join(5)
            service.server.server_close()

        self.addCleanup(close)

    def test_shared_reasoner_and_facts_are_used_for_manual_control(self):
        """手动start服从同一agent决策b；只在Facts落盘，stop通过同一命令出口。"""
        value = self.client.listening({'action': 'start'})
        self.assertEqual(value['target'], 'b')
        self.assertEqual(value['state'], 'armed')
        self.assertEqual(value['presence']['target'], 'b')
        self.assertEqual(self.client.presence()['target'], 'b')
        self.assertEqual(self.terminal.queue_command.call_args.args[0], 'b')
        self.assertEqual(self.terminal.queue_command.call_args.args[1]['type'], 'listening_start')
        self.assertEqual(self.fact_client.listening()['target'], 'b')
        self.assertTrue((self.root / 'facts/runtime/presence/listening.json').exists())
        self.assertFalse((self.root / 'proactive/runtime/presence/listening.json').exists())
        self.assertEqual(self.client.listening({'action': 'stop'})['state'], 'stopped')
        self.assertEqual(self.terminal.queue_command.call_args.args[1]['type'], 'listening_stop')

    def test_bad_actions_and_stopped_runtime_do_not_dispatch(self):
        """边界拒绝非法对象或动作；运行时停止后503且不会本地选另一台设备。"""
        http = JsonHttpClient(self.base)
        for body in ([], {'action': 'invalid'}):
            status, _ = http.request_response('POST', '/v1/listening', json.dumps(body).encode(), accept_errors=True)
            self.assertEqual(status, 400)
        status, _ = http.request_response('POST', '/v1/listening', b'{"action":"start"}',
                                         headers={'Origin': 'http://untrusted.invalid'}, accept_errors=True)
        self.assertEqual(status, 403)
        self.terminal.queue_command.assert_not_called()
        self.runtime.stop()
        with patch.object(self.client.transport, 'request', wraps=self.client.transport.request) as request:
            with self.assertRaisesRegex(RuntimeError, '503'):
                self.client.listening({'action': 'start'})
            request.assert_called_once()
        self.terminal.queue_command.assert_not_called()

    def test_control_requests_are_serialized(self):
        """两个并发HTTP动作不能同时运行底层监听切换，防止交叉start/stop。"""
        entered, release, second = threading.Event(), threading.Event(), threading.Event()
        calls = []

        def hold(body):
            """body为监听动作；阻塞首个动作，观察第二个是否能越过宿主锁。"""
            calls.append(body['action'])
            if len(calls) == 1:
                entered.set()
                release.wait(3)
            else:
                second.set()
            return {'ok': True}

        with patch.object(self.runtime.listening, 'handle_request', side_effect=hold), \
                concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            try:
                first = pool.submit(self.client.listening, {'action': 'start'})
                self.assertTrue(entered.wait(3))
                other = pool.submit(self.client.listening, {'action': 'stop'})
                self.assertFalse(second.wait(.05))
            finally:
                release.set()
            self.assertTrue(first.result(5)['ok'])
            self.assertTrue(other.result(5)['ok'])
        self.assertEqual(calls, ['start', 'stop'])
