"""功能：验证主动宿主只通过HTTP触发插件计划，数据与执行仍归插件服务。
实现：回环HTTP、真实Worker与临时Facts/Channels，不调用模型或实际消息平台。
注册参数：无，所有状态写入临时目录。
"""
import json
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from kernel.registry.ServiceCatalog import ServiceCatalog
from proactive.PluginSchedulerService import PluginSchedulerService
from pluginService.service.PluginRuntime import PluginRuntime


class PluginSchedulerServiceTests(unittest.TestCase):
    """检查跨服务触发、隔离错误及真实提醒入队。"""

    def test_cli_uses_registered_endpoint_and_authentication(self):
        """实际命令从服务目录取得调度地址和凭据，并返回同一个接收回执。"""
        import os
        import sys
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from kernel.process.ProcessManager import ProcessManager

        class Handler(BaseHTTPRequestHandler):
            """在回环地址校验调度请求。"""
            def do_POST(self):
                """仅在路径和测试凭据匹配时接受调度。"""
                ok = self.path == "/v1/schedule/tick" and self.headers.get("Authorization") == "Bearer fixture"
                self.send_response(200 if ok else 401)
                self.end_headers()
                self.wfile.write(b'{"ok":true,"key":"fixture-tick"}' if ok else b'{}')

        with TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            root = Path(folder)
            config = root / "services.json"
            config.write_text(json.dumps({"version": 1, "services": {"reminders": {
                "baseURL": "http://127.0.0.1:%d/v1" % server.server_port,
                "management": "external", "apiKeyEnv": "SYNLOVE_FIXTURE_TICK_KEY",
            }}}), encoding="utf-8")
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                repo = Path(__file__).resolve().parents[1]
                result = ProcessManager(root).run(
                    [sys.executable, "-X", "utf8", str(repo / "tools/RunBusinessTick.py"),
                     "--service", "reminders", "--timeout", "3"],
                    env={**os.environ, "SYNLOVE_SERVICE_CONFIG": str(config), "SYNLOVE_FIXTURE_TICK_KEY": "fixture"},
                    timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {"ok": True, "state": "accepted", "key": "fixture-tick"})
            finally:
                server.shutdown()
                thread.join(timeout=5)

    def test_disabled_and_failed_sources_do_not_block_other_plugin(self):
        """关闭端点不发请求；一个端点失败时另一个仍提交，不回退本机插件。"""
        registry = Mock()
        registry.get_service.side_effect = lambda name: {'management': 'disabled' if name == 'reminders' else 'external', 'name': name}
        with TemporaryDirectory() as root, patch('proactive.PluginSchedulerService.ServiceTransport') as transport:
            transport.return_value.request.return_value = b'{"ok":true,"key":"digest:fixture"}'
            service = PluginSchedulerService(root, registry)
            value = service.run_once()
            self.assertEqual(value['reminders']['reason'], 'disabled')
            self.assertEqual(value['digest']['state'], 'accepted')
            self.assertEqual(transport.call_count, 1)
            registry.get_service.side_effect = lambda name: {'management': 'external', 'name': name}
            transport.side_effect = lambda cfg: Mock(request=Mock(side_effect=OSError('fixture'))) if cfg['name'] == 'reminders' else Mock(request=Mock(return_value=b'{"ok":true,"skipped":"notDue"}'))
            value = service.run_once()
            self.assertFalse(value['reminders']['ok'])
            self.assertEqual(value['reminders']['errorType'], 'OSError')
            self.assertEqual(value['digest']['reason'], 'notDue')
            self.assertFalse((Path(root) / 'runtime/reminders.db').exists())

    def test_invalid_acceptance_is_not_reported_as_completed(self):
        """200但非法或拒绝回执仍为失败；接收键不等同于业务完成或投递成功。"""
        registry = Mock()
        registry.get_service.return_value = {'management': 'external'}
        with TemporaryDirectory() as root, patch('proactive.PluginSchedulerService.ServiceTransport') as transport:
            for reply in [b'[]', b'{"ok":false}', b'{"ok":true}', b'{"ok":true,"skipped":"unknown"}']:
                transport.return_value.request.return_value = reply
                value = PluginSchedulerService(root, registry).run_once()
                self.assertTrue(all(row['state'] == 'failed' for row in value.values()))

    def test_legacy_internal_flag_does_not_start_second_scheduler(self):
        """旧scheduler=internal配置不能重新拉起插件内循环，只保留外部触发接口。"""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'services.json'
            path.write_text(json.dumps({'version': 1, 'services': {'digest': {
                'baseURL': 'http://127.0.0.1:1/v1', 'management': 'external', 'scheduler': 'internal'}}}), encoding='utf-8')
            host = PluginRuntime.create_host('digest', ServiceCatalog(path), root)
            with patch('microServices.ServiceHost.BoundedHttpServer'), patch('microServices.ServiceHost.threading.Thread') as threads:
                host.serve('127.0.0.1', 0)
                threads.assert_not_called()

    def test_real_plugin_worker_to_channels_and_facts(self):
        """Proactive→插件HTTP→真实Worker→Channels→Facts，提醒库只在插件根且只投递一次。"""
        from NotificationIngressTests import NotificationIngressTests
        from pluginService.plugins.reminders.ReminderRepository import ReminderRepository
        fixture = NotificationIngressTests()
        fixture.setUp()
        try:
            root = fixture.root / 'plugins'
            root.mkdir()
            path = root / 'services.json'
            path.write_text(json.dumps({'version': 1, 'services': {
                'reminders': {'baseURL': 'http://127.0.0.1:1/v1', 'management': 'external'},
                'digest': {'management': 'disabled'}, 'channels': fixture.channel_config}}), encoding='utf-8')
            repo = ReminderRepository(root / 'runtime/reminders.db')
            repo.add('isolated reminder', '2000-01-01 00:00:00', None, '2000-01-01 00:00:00')
            host = PluginRuntime.create_host('reminders', ServiceCatalog(path), root)
            thread = threading.Thread(target=host.serve, args=('127.0.0.1', 0), daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 15
                while host.server is None and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(host.server)
                remote = Mock()
                cfg = ServiceCatalog(path).get_service('reminders')
                cfg['baseURL'] = 'http://127.0.0.1:%d/v1' % host.server.server_port
                remote.get_service.side_effect = lambda name: cfg if name == 'reminders' else {'management': 'disabled'}
                proactive = fixture.root / 'proactive'
                client = PluginSchedulerService(proactive, remote)
                result = client.run_once()['reminders']
                self.assertEqual(result['state'], 'accepted')
                operation = host.store.get(result['key'])
                while operation['state'] == 'running' and time.monotonic() < deadline:
                    time.sleep(.05)
                    operation = host.store.get(result['key'])
                self.assertEqual(operation['state'], 'done', operation)
                self.assertEqual(operation['result']['result']['fired'], 1, operation)
                self.assertEqual(len(fixture.client.pending()), 1)
                self.assertEqual(repo.pending(), [])
                client.run_once()
                self.assertEqual(len(fixture.client.pending()), 1)
                self.assertFalse((proactive / 'runtime/reminders.db').exists())
            finally:
                host.server.shutdown()
                thread.join(10)
                host.close()
        finally:
            fixture.tearDown()

    def test_real_news_http_claim_is_not_repeated(self):
        """新闻计划由所属库领取，Proactive经HTTP触发一次；MCP提交替身阻止模型与外网调用。"""
        from pluginService.plugins.news.NewsSchedule import NewsSchedule
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'services.json'
            path.write_text(json.dumps({'version': 1, 'services': {'digest': {
                'baseURL': 'http://127.0.0.1:1/v1', 'management': 'external', 'scheduler': 'internal'}}}), encoding='utf-8')
            host = PluginRuntime.create_host('digest', ServiceCatalog(path), root)
            NewsSchedule(root, host.state / 'schedule.sqlite').configure({'action': 'set', 'time': '00:00'}, None)
            thread = threading.Thread(target=host.serve, args=('127.0.0.1', 0), daemon=True)
            with patch.object(host, 'submit', return_value={'state': 'running'}) as submit:
                thread.start()
                try:
                    deadline = time.monotonic() + 5
                    while host.server is None and thread.is_alive() and time.monotonic() < deadline:
                        time.sleep(.01)
                    self.assertIsNotNone(host.server)
                    cfg = ServiceCatalog(path).get_service('digest')
                    cfg['baseURL'] = 'http://127.0.0.1:%d/v1' % host.server.server_port
                    registry = Mock()
                    registry.get_service.side_effect = lambda name: cfg if name == 'digest' else {'management': 'disabled'}
                    client = PluginSchedulerService(root / 'proactive', registry)
                    self.assertEqual(client.run_once()['digest']['state'], 'accepted')
                    self.assertEqual(client.run_once()['digest']['reason'], 'notDue')
                    submit.assert_called_once()
                    self.assertTrue(submit.call_args.kwargs['internal'])
                    self.assertEqual(submit.call_args.args[0]['message']['params']['name'], 'digest_run')
                finally:
                    host.server.shutdown()
                    thread.join(5)
                    host.close()
