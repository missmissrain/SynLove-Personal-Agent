"""功能：验证后台经Channels→Facts的真实持久通知入队闭环。
实现：两个临时HTTP服务与临时库，覆盖重试、鉴权、冲突和断网；不发送QQ。
注册参数：无，运行unittest发现本类即可。
"""

import concurrent.futures
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.append(os.environ.get('SYNLOVE_TEST_BACKEND_ROOT',
                str(Path(__file__).resolve().parents[2] / 'backend-service')))

from channels.GatewayService import GatewayService
from channels.NotificationPublisher import NotificationPublisher
from facts.FactsService import FactsService
from facts.NotificationClient import NotificationClient
from facts.notifications.NotificationApi import NotificationApi


class NotificationIngressTests(unittest.TestCase):
    """业务只持有通道HTTP客户端，状态只由Facts持久化。"""

    def setUp(self):
        """无参数；启动真实Facts与Channels，所有数据库写入临时根。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'INGRESS_KEY': 'fixture', 'WRONG_INGRESS_KEY': 'wrong'})
        self.env.start()
        self.config = {'apiKeyEnv': 'INGRESS_KEY', 'management': 'external', 'timeoutSeconds': 15}
        self.facts = FactsService(self.root / 'facts', port=0,
                                 notifications=NotificationApi(self.root / 'facts', self.config))
        self.start_service(self.facts)
        self.client = NotificationClient(config={**self.config,
            'baseURL': 'http://127.0.0.1:%d/v1' % self.facts.server.server_port})
        catalog = self.root / 'services.json'
        catalog.write_text(json.dumps({'version': 1, 'services': {'facts': {
            'baseURL': 'http://127.0.0.1:%d/v1' % self.facts.server.server_port,
            'management': 'external', 'timeoutSeconds': 3}}}), encoding='utf-8')
        os.environ['SYNLOVE_SERVICE_CONFIG'] = str(catalog)
        self.gateway = GatewayService(self.root / 'channels', port=0, notification_config=self.config)
        self.gateway.gateway.relay.notifications = self.client
        self.start_service(self.gateway)
        self.channel_config = {**self.config,
            'baseURL': 'http://127.0.0.1:%d/v1' % self.gateway.server.server_port}
        self.publisher = NotificationPublisher(config=self.channel_config)

    def start_service(self, service):
        """service为临时宿主；等待HTTP监听建立，失败显式报错。"""
        threading.Thread(target=service.serve_forever, daemon=True).start()
        for _ in range(500):
            if service.server is not None:
                return
            time.sleep(.01)
        self.fail('服务监听未建立')

    def tearDown(self):
        """无参数；仅关闭本测试创建的服务和临时目录。"""
        for service in (self.gateway, self.facts):
            service.server.shutdown()
            service.server.server_close()
        self.env.stop()
        self.temp.cleanup()

    def test_concurrent_retry_and_ack_receipt(self):
        """无参数；并发入队只有一条，确认后再次提交不重新投递，冲突正文拒绝。"""
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(lambda _: self.publisher.push('后台通知', 'reminder:1:due'), range(12)))
        ident = hashlib.sha256(b'reminder:1:due').hexdigest()
        self.assertEqual({row['id'] for row in rows}, {ident})
        self.assertTrue(all(row['state'] == 'queued' for row in rows))
        self.assertEqual(len(self.client.pending()), 1)
        self.client.acknowledge(ident)
        self.publisher.push('后台通知', 'reminder:1:due')
        self.assertEqual(self.client.pending(), [])
        with self.assertRaisesRegex(RuntimeError, '400'):
            self.publisher.push('冲突正文', 'reminder:1:due')
        self.assertFalse((self.root / 'channels/runtime/facts/notifications.sqlite').exists())

    def test_authentication_and_storage_path_rejection(self):
        """无参数；错误密钥不落库，业务不能通过API选择数据库。"""
        wrong = NotificationPublisher(config={**self.channel_config, 'apiKeyEnv': 'WRONG_INGRESS_KEY'})
        for text in ('不能写入', '欣' * 30000):
            with self.assertRaisesRegex(RuntimeError, '401'):
                wrong.push(text, 'wrong-auth')
        self.assertFalse((self.root / 'facts/runtime/facts/notifications.sqlite').exists())
        with self.assertRaisesRegex(RuntimeError, '400'):
            self.publisher.transport.request('POST', '/notifications',
                b'{"text":"test","key":"key","path":"private.sqlite"}')

    def test_lost_response_retries_stable_operation(self):
        """无参数；实际入队后丢响应，重试仍使用同一operation键，不生成重复通知。"""
        original = self.publisher.transport.request

        def lose_response(*args, **kwargs):
            """args/kwargs为真实请求；入队后模拟客户端没有收到确认。"""
            original(*args, **kwargs)
            raise OSError('fixture response lost')

        with patch.dict(os.environ, {'SYNLOVE_OPERATION_ID': 'digest:request-one'}):
            with patch.object(self.publisher.transport, 'request', lose_response), self.assertRaises(OSError):
                self.publisher.push('任务结果')
            result = self.publisher.push('任务结果')
        self.assertEqual(result['id'], hashlib.sha256(b'result:digest:request-one').hexdigest())
        self.assertEqual(len(self.client.pending()), 1)

    def test_facts_failure_is_not_reported_as_queued(self):
        """无参数；Facts不可用时Channels必须失败，不落本地备用库、不返回queued。"""
        with patch.object(self.client, 'enqueue', side_effect=OSError('fixture offline')):
            with self.assertRaisesRegex(RuntimeError, '500'):
                self.publisher.push('断网', 'offline')
        self.assertEqual(self.client.pending(), [])

    def test_daily_reminder_crash_retry_and_next_due_event(self):
        """无参数；真实提醒入队后业务崩溃，重试去重，次日相同提醒仍能产生新通知。"""
        from pluginService.plugins.reminders.ReminderRepository import ReminderRepository
        from pluginService.plugins.reminders.ReminderScheduler import ReminderScheduler
        from pluginService.plugins.reminders.ReminderTick import ReminderTick
        repo = ReminderRepository(self.root / 'reminders.sqlite')
        key = repo.add('每日测试', '2030-01-01 08:30:00', '08:30', '2030-01-01 00:00:00')
        now = [time.mktime(time.strptime('2030-01-01 09:00', '%Y-%m-%d %H:%M'))]
        tick = ReminderTick(self.root)
        scheduler = ReminderScheduler(repo, tick._deliver, clock=lambda: now[0])
        with patch('pluginService.plugins.reminders.ReminderTick.NotificationPublisher', return_value=self.publisher):
            with patch.object(repo, 'complete', side_effect=RuntimeError('fixture crash after enqueue')):
                with self.assertRaisesRegex(RuntimeError, 'fixture crash'):
                    scheduler.fire_due()
            self.assertEqual(len(self.client.pending()), 1)
            self.assertEqual(scheduler.fire_due(), 1)
            self.assertEqual(scheduler.fire_due(), 0)
            self.assertEqual(len(self.client.pending()), 1)
            first = self.client.pending()[0]['id']
            self.client.acknowledge(first)
            now[0] += 86400
            self.assertEqual(scheduler.fire_due(), 1)
        second = self.client.pending()[0]['id']
        self.assertEqual(first, hashlib.sha256(f'reminder:{key}:2030-01-01 08:30:00'.encode()).hexdigest())
        self.assertEqual(second, hashlib.sha256(f'reminder:{key}:2030-01-02 08:30:00'.encode()).hexdigest())
        self.assertNotEqual(first, second)

    def test_canonical_news_worker_persists_without_platform_credentials(self):
        """无参数；真实新闻Worker经假RSS/模型与真实Channels入队，不需要QQ账号，二次采集不重复。"""
        import json
        from http.server import ThreadingHTTPServer
        from FakeModelHandler import FakeModelHandler
        from kernel.transport.McpHttpClient import McpHttpClient
        from pluginService.service.PluginService import PluginService
        server = ThreadingHTTPServer(('127.0.0.1', 0), FakeModelHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = 'http://127.0.0.1:%d' % server.server_port
            config = self.root / 'news-services.json'
            config.write_text(json.dumps({'version': 1, 'services': {
                'channels': self.channel_config,
                'rsshub': {'baseURL': base, 'management': 'external', 'timeoutSeconds': 10},
                'llm': {'baseURL': base + '/v1', 'management': 'external',
                        'timeoutSeconds': 10, 'model': 'fake-model'},
                'plugins': {'baseURL': 'http://127.0.0.1:8830', 'management': 'external',
                            'timeoutSeconds': 30},
                'digest': {'implementation': 'backend', 'backendRoot': str(self.root),
                           'businessConfigPath': str(self.root / 'news.json'),
                           'databasePath': str(self.root / 'news.sqlite'),
                           'dataDir': str(self.root / 'digest')}}}), encoding='utf-8')
            business = self.root / 'news.json'
            business.write_text(json.dumps({'enabled': True, 'interest': '测试新闻',
                'sources': [{'type': 'rsshub', 'name': 'fake', 'path': '/fake-feed', 'limit': 2}],
                'hot': {'enabled': False}, 'push': {'channel': 'qq'}}), encoding='utf-8')
            env = {'SYNLOVE_SERVICE_CONFIG': str(config), 'SYNLOVE_DIGEST_CONFIG': str(business),
                   'SYNLOVE_DIGEST_DB': str(self.root / 'news.sqlite'),
                   'SYNLOVE_DIGEST_LOG': str(self.root / 'news.log'),
                   'SYNLOVE_OPERATION_ID': 'digest:canonical-news-one',
                   'PYTHONPATH': str(Path(__file__).resolve().parents[1]) + os.pathsep +
                                 os.environ.get('PYTHONPATH', '')}
            with patch.dict(os.environ, env):
                shutil.copytree(Path(__file__).resolve().parents[1] / 'pluginService',
                                self.root / 'pluginService', ignore=shutil.ignore_patterns('__pycache__'))
                plugin = PluginService(self.root, port=0)
                self.start_service(plugin)
                try:
                    client = McpHttpClient('http://127.0.0.1:%d/mcp' % plugin.server.server_port)
                    for _ in range(2):
                        result = client.call_tool('news_run', {})
                        self.assertFalse(result.get('isError'), result)
                finally:
                    plugin.server.shutdown()
                    plugin.server.server_close()
            notices = self.client.pending()
            self.assertEqual(len(notices), 1)
            self.assertEqual(notices[0]['id'], hashlib.sha256(b'result:digest:canonical-news-one').hexdigest())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)
