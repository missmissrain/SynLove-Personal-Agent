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
from microServices.ServiceManager import ServiceManager
from pluginService.service.PluginScheduleService import PluginScheduleService
from pluginService.service.PluginHttpHandler import PluginHttpHandler
from functools import partial
from http.server import ThreadingHTTPServer
from types import SimpleNamespace


class PluginSchedulerServiceTests(unittest.TestCase):
    """检查跨服务触发、隔离错误及真实提醒入队。"""

    def start_schedule(self, root, registry, app=None):
        """root/registry 为临时插件数据和目录；app 可替换新闻模型，返回真实 HTTP 宿主。"""
        schedule = PluginScheduleService(root, app or Mock())
        service = SimpleNamespace(token="", schedule=schedule, server=None)
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(PluginHttpHandler, service=service))
        service.server = server
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return schedule, server, thread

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
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                ok = (self.path == "/v1/schedule/tick" and body == {"plugin": "reminders"}
                      and self.headers.get("Authorization") == "Bearer fixture")
                self.send_response(200 if ok else 401)
                self.end_headers()
                self.wfile.write(b'{"ok":true,"key":"fixture-tick"}' if ok else b'{}')

        with TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            root = Path(folder)
            config = root / "services.json"
            config.write_text(json.dumps({"version": 1, "services": {"plugins": {
                "baseURL": "http://127.0.0.1:%d" % server.server_port,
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

    def test_failed_source_does_not_block_other_plugin(self):
        """一个插件请求失败时另一个仍提交，不回退本机插件。"""
        registry = Mock()
        registry.get_service.side_effect = lambda name: {'management': 'external', 'name': name}
        with TemporaryDirectory() as root, patch('proactive.PluginSchedulerService.ServiceTransport') as transport:
            transport.return_value.request.return_value = b'{"ok":true,"key":"digest:fixture"}'
            service = PluginSchedulerService(root, registry)
            value = service.run_once()
            self.assertEqual(value['reminders']['state'], 'accepted')
            self.assertEqual(value['digest']['state'], 'accepted')
            self.assertEqual(transport.call_count, 2)
            transport.return_value.request.side_effect = lambda method, path, body: (
                (_ for _ in ()).throw(OSError('fixture')) if b'reminders' in body
                else b'{"ok":true,"skipped":"notDue"}')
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
        """旧 digest 角色已退役，旧 internal 配置不能重新拉起第二个调度器。"""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'services.json'
            path.write_text(json.dumps({'version': 1, 'services': {'digest': {
                'baseURL': 'http://127.0.0.1:1/v1', 'management': 'external', 'scheduler': 'internal'}}}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '统一插件服务'):
                ServiceManager(root, ServiceCatalog(path)).ensure_service('digest')

    def test_real_plugin_worker_to_channels_and_facts(self):
        """Proactive→插件HTTP→真实Worker→Channels→Facts，提醒库只在插件根且只投递一次。"""
        from NotificationIngressTests import NotificationIngressTests
        from pluginService.plugins.reminders.ReminderRepository import ReminderRepository
        from pluginService.plugins.reminders.Plugin import Plugin
        fixture = NotificationIngressTests()
        fixture.setUp()
        try:
            root = fixture.root / 'plugins'
            root.mkdir()
            path = root / 'services.json'
            path.write_text(json.dumps({'version': 1, 'services': {
                'plugins': {'baseURL': 'http://127.0.0.1:8830', 'management': 'external',
                            'pluginData': {'reminders': {'databasePath': 'runtime/reminders.db'},
                                           'news': {}}},
                'channels': fixture.channel_config}}), encoding='utf-8')
            repo = ReminderRepository(root / 'runtime/reminders.db')
            repo.add('isolated reminder', '2000-01-01 00:00:00', None, '2000-01-01 00:00:00')
            registry = ServiceCatalog(path)
            publisher = patch('pluginService.plugins.reminders.ReminderTick.NotificationPublisher',
                              return_value=fixture.publisher)
            publisher.start()
            app = Mock()
            app.plugin.return_value = Plugin(root, repo=repo)
            app.invoke.side_effect = lambda name, action, payload: app.plugin(name).handle(action, payload)
            schedule, server, thread = self.start_schedule(root, registry, app)
            try:
                deadline = time.monotonic() + 15
                remote = Mock()
                remote.get_service.return_value = {'baseURL': 'http://127.0.0.1:%d' % server.server_port,
                                                   'management': 'external', 'timeoutSeconds': 5,
                                                   'apiKeyEnv': ''}
                proactive = fixture.root / 'proactive'
                client = PluginSchedulerService(proactive, remote)
                result = client.tick('reminders')[1]
                self.assertEqual(result['state'], 'accepted')
                store = schedule.stores['reminders']
                operation = store.get(result['key'])
                while operation['state'] == 'running' and time.monotonic() < deadline:
                    time.sleep(.05)
                    operation = store.get(result['key'])
                self.assertEqual(operation['state'], 'done', operation)
                self.assertEqual(operation['result']['fired'], 1, operation)
                self.assertEqual(len(fixture.client.pending()), 1)
                self.assertEqual(repo.pending(), [])
                client.tick('reminders')
                self.assertEqual(len(fixture.client.pending()), 1)
                self.assertFalse((proactive / 'runtime/reminders.db').exists())
            finally:
                server.shutdown()
                thread.join(10)
                schedule.close()
                server.server_close()
                publisher.stop()
        finally:
            fixture.tearDown()

    def test_real_news_http_claim_is_not_repeated(self):
        """新闻计划由所属库领取，Proactive 经统一插件 HTTP 触发一次；模型调用用替身隔离。"""
        from pluginService.plugins.news.NewsSchedule import NewsSchedule
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'services.json'
            path.write_text(json.dumps({'version': 1, 'services': {'plugins': {
                'baseURL': 'http://127.0.0.1:8830', 'management': 'external',
                'pluginData': {'reminders': {}, 'news': {}}}}}), encoding='utf-8')
            plan = NewsSchedule(root)
            plan.configure({'action': 'set', 'time': '00:00'}, None)
            app = Mock()
            def invoke(name, action, payload):
                """name/action/payload 为新闻内部动作；真实计划库领取，模型执行用替身。"""
                if action == 'claim_due':
                    return {'key': plan.claim_due()}
                if action == 'confirm_enqueued':
                    plan.confirm_enqueued(payload['key'])
                    return {'ok': True}
                return {'content': [{'type': 'text', 'text': 'fixture'}]}
            app.invoke.side_effect = invoke
            schedule, server, thread = self.start_schedule(root, ServiceCatalog(path), app)
            try:
                registry = Mock()
                registry.get_service.return_value = {'baseURL': 'http://127.0.0.1:%d' % server.server_port,
                                                     'management': 'external', 'timeoutSeconds': 5,
                                                     'apiKeyEnv': ''}
                client = PluginSchedulerService(root / 'proactive', registry)
                key = client.tick('digest')[1]['key']
                store = schedule.stores['news']
                deadline = time.monotonic() + 5
                while store.get(key)['state'] == 'running' and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertEqual(store.get(key)['state'], 'done')
                self.assertEqual(client.tick('digest')[1]['reason'], 'notDue')
                self.assertIn(('news', 'run', {}), [call.args for call in app.invoke.call_args_list])
            finally:
                server.shutdown()
                thread.join(5)
                schedule.close()
                server.server_close()

    def test_failed_news_run_keeps_daily_schedule_unconfirmed(self):
        """无参数；新闻执行失败后保留当日计划和未知回执，不把已排队误写成已完成。"""
        from pluginService.plugins.news.NewsSchedule import NewsSchedule
        with TemporaryDirectory() as folder:
            root = Path(folder)
            plan = NewsSchedule(root)
            plan.configure({'action': 'set', 'time': '00:00'}, None)
            app = Mock()

            def invoke(name, action, payload):
                """name/action/payload 为插件调用；模拟新闻执行失败与真实计划读取。"""
                if action == 'claim_due':
                    return {'key': plan.claim_due()}
                if action == 'run':
                    raise RuntimeError('fixture-news-failure')
                if action == 'confirm_enqueued':
                    plan.confirm_enqueued(payload['key'])
                return {'ok': True}

            app.invoke.side_effect = invoke
            service = PluginScheduleService(root, app)
            try:
                key = service.tick('news')['key']
                deadline = time.monotonic() + 5
                while service.stores['news'].get(key)['state'] == 'running' and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertEqual(service.stores['news'].get(key)['state'], 'unknown')
                self.assertEqual(plan.claim_due(), key)
                self.assertEqual(service.tick('news')['errorType'], 'UnknownOutcome')
                self.assertFalse(any(call.args[1] == 'confirm_enqueued' for call in app.invoke.call_args_list))
            finally:
                service.close()

    def test_backend_data_root_is_shared_by_plugin_and_schedule(self):
        """插件 MCP 与主动调度共用 Backend 数据根和自定义库路径，不创建开发仓库的替身库。"""
        from pluginService.service.PluginServiceApp import PluginServiceApp
        from pluginService.plugins.reminders.ReminderRepository import ReminderRepository
        from pluginService.plugins.news.NewsSchedule import NewsSchedule
        with TemporaryDirectory() as folder:
            root = Path(folder)
            backend = root / 'backend'
            cfg = {'version': 1, 'services': {'plugins': {
                'baseURL': 'http://127.0.0.1:8830', 'management': 'external',
                'pluginData': {
                    'reminders': {'root': 'backend', 'databasePath': 'runtime/custom-reminders.db'},
                    'news': {'root': 'backend'}}}}}
            config = root / 'services.json'
            config.write_text(json.dumps(cfg), encoding='utf-8')
            repo = ReminderRepository(backend / 'runtime/custom-reminders.db')
            repo.add('owner fixture', '2036-12-01 00:00:00', None, '2000-01-01 00:00:00')
            source = Path(__file__).resolve().parents[1] / 'pluginService'
            app = PluginServiceApp(source, data_roots={'reminders': backend, 'news': backend},
                                   data_configs={'reminders': cfg['services']['plugins']['pluginData']['reminders'],
                                                 'news': cfg['services']['plugins']['pluginData']['news']})
            self.assertEqual(app.plugin('reminders').repo.snapshot()['total'], 1)
            plan = NewsSchedule(backend)
            plan.configure({'action': 'set', 'time': '23:59'}, None)
            service = PluginScheduleService(root, app)
            try:
                self.assertEqual(service.tick('news')['skipped'], 'notDue')
                self.assertEqual(app.plugin('news').handle('snapshot', {})['schedule']['hhmm'], '23:59')
                self.assertFalse((root / 'runtime/reminders.db').exists())
                self.assertFalse((root / 'runtime/microServices/digest/schedule.sqlite').exists())
            finally:
                service.close()
