"""功能：验证持久通知事实API的幂等、确认、旧格式兼容与认证。
实现：真实Facts HTTP、临时数据库及并发客户端，不连接QQ、不发送消息。注册参数：无。
"""

import concurrent.futures
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend-service'))
from facts.FactsService import FactsService
from facts.NotificationClient import NotificationClient
from facts.notifications.NotificationApi import NotificationApi


class NotificationFactsTests(unittest.TestCase):
    """通知事实只能经所属HTTP读写，保留至少一次传输与稳定收据。"""

    def setUp(self):
        """无参数；建立带认证的临时Facts服务，数据库直到认证通过后才创建。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / 'runtime/facts/notifications.sqlite'
        self.env = patch.dict(os.environ, {'NOTIFICATION_FACTS_KEY': 'fixture', 'NOTIFICATION_WRONG_KEY': 'wrong'})
        self.env.start()
        self.config = {'apiKeyEnv': 'NOTIFICATION_FACTS_KEY', 'management': 'external', 'timeoutSeconds': 15}
        self._start()

    def _start(self):
        """无参数；启动同一所属目录的新HTTP宿主，更新客户端到真实随机端口。"""
        self.service = FactsService(self.root, port=0, notifications=NotificationApi(self.root, self.config))
        self.thread = threading.Thread(target=self.service.serve_forever, daemon=True)
        self.thread.start()
        for _ in range(500):
            if self.service.server:
                break
            time.sleep(.01)
        self.config['baseURL'] = 'http://127.0.0.1:%d/v1' % self.service.server.server_port
        self.client = NotificationClient(config=self.config)

    def _stop(self):
        """无参数；停止所属HTTP服务，不触碰其他进程或生产端口。"""
        self.service.server.shutdown()
        self.service.server.server_close()
        self.thread.join(5)

    def tearDown(self):
        """无参数；回收服务、环境和临时库。"""
        self._stop()
        self.env.stop()
        self.temp.cleanup()

    def test_concurrent_deduplication_and_restart_receipts(self):
        """无参数；40次真实HTTP并发写同一事件仅一条，重启和重复确认仍保留去重收据。"""
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            ids = list(pool.map(lambda _: self.client.enqueue('测试通知', 'event-1'), range(40)))
        self.assertEqual(set(ids), {hashlib.sha256(b'event-1').hexdigest()})
        self.assertEqual(len(self.client.pending()), 1)
        self.client.acknowledge(ids[0])
        self.client.acknowledge(ids[0])
        self._stop()
        self._start()
        self.assertEqual(self.client.enqueue('测试通知', 'event-1'), ids[0])
        self.assertEqual(self.client.pending(), [])
        with self.assertRaisesRegex(RuntimeError, '400'):
            self.client.enqueue('不同正文', 'event-1')

    def test_authentication_and_payload_cannot_choose_storage(self):
        """无参数；错误认证不创建库，路径注入与无效稳定ID被拒绝。"""
        wrong = NotificationClient(config={**self.config, 'apiKeyEnv': 'NOTIFICATION_WRONG_KEY'})
        with self.assertRaisesRegex(RuntimeError, '401'):
            wrong.pending()
        self.assertFalse(self.path.exists())
        for body in ({'text': '通知', 'key': 'event', 'path': '../private.sqlite'},
                     {'text': '通知', 'key': ''}, {'text': ' ', 'key': 'event'}):
            with self.subTest(body=body), self.assertRaisesRegex(RuntimeError, '400'):
                self.client.transport.request('POST', '/facts/notifications', json.dumps(body).encode())
        with self.assertRaises(ValueError):
            self.client.acknowledge('../escape')
        with self.assertRaisesRegex(RuntimeError, '400'):
            self.client.acknowledge('0' * 64)
        self.assertFalse((self.root / 'private.sqlite').exists())

    def test_legacy_table_and_id_are_preserved(self):
        """无参数；旧四列表与SHA256键直接被所属服务读取，确认不删除旧记录。"""
        self.path.parent.mkdir(parents=True)
        ident = hashlib.sha256(b'legacy-key').hexdigest()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE notifications(id TEXT PRIMARY KEY,text TEXT NOT NULL,created REAL NOT NULL,acked REAL)')
            db.execute('INSERT INTO notifications VALUES(?,?,?,NULL)', (ident, '旧通知', 1))
        self.assertEqual(self.client.pending(), [{'id': ident, 'text': '旧通知', 'created': 1}])
        self.assertEqual(self.client.enqueue('旧通知', 'legacy-key'), ident)
        self.client.acknowledge(ident)
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute('SELECT id,text,created,acked FROM notifications').fetchone()
        self.assertEqual(row[:3], (ident, '旧通知', 1))
        self.assertIsNotNone(row[3])

    def test_lost_ack_response_does_not_replay_notification(self):
        """无参数；确认已经落库但响应丢失，重试和服务重启不会再次返回已接收通知。"""
        ident = self.client.enqueue('确认丢包', 'lost-ack')
        original = self.client._request

        def lose_response(method, suffix='', body=None):
            """method/suffix/body为原请求；真实完成确认后模拟链路丢失。"""
            original(method, suffix, body)
            raise OSError('fixture response lost')

        with patch.object(self.client, '_request', lose_response), self.assertRaises(OSError):
            self.client.acknowledge(ident)
        self._stop()
        self._start()
        self.client.acknowledge(ident)
        self.assertEqual(self.client.pending(), [])
        self.assertEqual(self.client.enqueue('确认丢包', 'lost-ack'), ident)
        self.assertEqual(self.client.pending(), [])

    def test_unicode_payload_keeps_legacy_character_capacity(self):
        """无参数；旧协议允许30000个中文字符，HTTP字节上限不能把合法正文误拒。"""
        text = '欣' * 30000
        ident = self.client.enqueue(text, 'unicode-limit')
        self.assertEqual(self.client.pending()[0]['text'], text)
        self.client.acknowledge(ident)
        self.assertEqual(self.client.pending(), [])

    def test_real_channel_receiver_persists_before_facts_ack(self):
        """真实通知HTTP在确认前检查所属QQ仓储；协议传输替身不连接平台。"""
        from channels.NotificationPuller import NotificationPuller
        from facts.qq.QqRepository import QqRepository
        caller = self.root / 'caller'
        config = caller / 'config/channelTargets.json'
        config.parent.mkdir(parents=True)
        config.write_text('{"qq":{"userOpenid":"fixture-user"}}', encoding='utf-8')
        ident = self.client.enqueue('真实通道接收', 'receive-1')
        repository = QqRepository(self.root / 'qq-state.sqlite')
        original = self.client.acknowledge

        def enqueue(action, args, key):
            """action/args/key为协议边界；只替换传输，实际使用QQ所属事务仓储。"""
            self.assertEqual(action, 'qq.enqueue')
            row = repository.enqueue(args)['outbox']
            return {'ok': True, 'value': {'id': row['id']}}

        def acknowledge(value):
            """value为通知ID；通过真实HTTP确认前核对已持久登记的QQ消息。"""
            self.assertEqual(value, ident)
            rows = repository.list_pending({})['outbox']
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['text'], '真实通道接收')
            return original(value)

        with patch.dict(os.environ, {'DSH_HOME': str(caller / 'instance')}), \
             patch('channels.NotificationPuller.ConnectorProcess.for_root') as connector, \
             patch.object(self.client, 'acknowledge', acknowledge):
            connector.return_value.call.side_effect = enqueue
            result = NotificationPuller(caller, notifications=self.client).pull_results()
        self.assertEqual(result, {'accepted': 1, 'errors': []})
        self.assertEqual(self.client.pending(), [])
        self.assertFalse((caller / 'instance/backendNotifications').exists())

    def test_receiver_ack_failure_keeps_durable_outbox_and_pending_retry(self):
        """确认前断网时持久出站保留；重试沿稳定幂等键复用同一队列项。"""
        from channels.NotificationPuller import NotificationPuller
        from facts.qq.QqRepository import QqRepository
        caller = self.root / 'caller'
        config = caller / 'config/channelTargets.json'
        config.parent.mkdir(parents=True)
        config.write_text('{"qq":{"userOpenid":"fixture-user"}}', encoding='utf-8')
        repository = QqRepository(self.root / 'qq-state.sqlite')
        ident = self.client.enqueue('确认失败待重试', 'receive-2')

        def enqueue(action, args, key):
            """action/args/key为协议提交；真实仓储在重复请求时返回同一ID。"""
            return {'ok': True, 'value': {'id': repository.enqueue(args)['outbox']['id']}}

        with patch.dict(os.environ, {'DSH_HOME': str(caller / 'instance')}), \
             patch('channels.NotificationPuller.ConnectorProcess.for_root') as connector:
            connector.return_value.call.side_effect = enqueue
            with patch.object(self.client, 'acknowledge', side_effect=OSError('fixture offline')):
                failed = NotificationPuller(caller, notifications=self.client).pull_results()
            self.assertEqual(failed, {'accepted': 0, 'errors': ['facts:OSError']})
            self.assertEqual(len(repository.list_pending({})['outbox']), 1)
            self.assertEqual(len(self.client.pending()), 1)
            self.assertEqual(NotificationPuller(caller, notifications=self.client).pull_results(),
                             {'accepted': 1, 'errors': []})
            self.assertEqual(len(repository.list_pending({})['outbox']), 1)
        self.assertEqual(self.client.pending(), [])
