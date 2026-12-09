"""功能：验证 Core 所属任务库的只读 HTTP 查询与鉴权。

实现：真实 ServiceHost、回环端口和临时任务数据库，客户端不持有数据库路径。
注册参数：无，不启动 Harness 或外部模型。
"""

import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from kernel.registry.ServiceCatalog import ServiceCatalog
from microServices.ServiceHost import ServiceHost
from kernel.transport.ServiceTransport import ServiceTransport
from services.CoreTaskClient import CoreTaskClient


class CoreTaskApiTests(unittest.TestCase):
    """验证任务查询通过现有 Core 认证入口访问唯一固定数据库。"""

    def setUp(self):
        """无参数；创建临时 Core 宿主和两条任务。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / 'runtime/agentTasks/taskStore.sqlite'
        self.path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE agentTasks(id TEXT, state TEXT, origin TEXT, request TEXT, created INTEGER, result TEXT, error TEXT, notice TEXT, updated INTEGER, progress TEXT)')
            db.executemany('INSERT INTO agentTasks VALUES(?,?,?,?,?,?,?,?,?,?)', [
                ('old', 'succeeded', 'delivery:abc', '旧任务', 100, '', '', '', 100, ''),
                ('new', 'running', 'delivery:abc', '新任务', 200, '结果', '', '', 200, '步骤')])
        progress = self.path.parent / 'progress' / 'new.jsonl'
        progress.parent.mkdir(parents=True)
        progress.write_text('{"text":"第一步"}\n无效行\n{"text":"第二步"}\n', encoding='utf-8')
        self.before = hashlib.sha256(self.path.read_bytes()).hexdigest()
        config = self.root / 'ServiceConfig.json'
        config.write_text(json.dumps({'version': 1, 'services': {'core': {
            'baseURL': 'http://127.0.0.1:1/v1', 'management': 'external', 'timeoutSeconds': 5,
            'apiKeyEnv': 'CORE_TASK_TEST_KEY', 'terminalRuntime': False}}}), encoding='utf-8')
        self.env = patch.dict(os.environ, {'CORE_TASK_TEST_KEY': 'fixture',
                                          'SYNLOVE_SERVICE_CONFIG': str(config)})
        self.env.start()
        registry = ServiceCatalog(config)
        self.host = ServiceHost('core', registry, root=self.root)
        self.thread = threading.Thread(target=self.host.serve, args=('127.0.0.1', 0), daemon=True)
        self.thread.start()
        for _ in range(100):
            if self.host.server and hasattr(self.host.server, 'service'):
                break
            time.sleep(.01)
        self.cfg = {**registry.get_service('core'),
                    'baseURL': 'http://127.0.0.1:%d/v1' % self.host.server.server_port}
        self.client = CoreTaskClient(config=self.cfg)
        config.write_text(json.dumps({'version': 1, 'services': {'core': self.cfg}}), encoding='utf-8')

    def tearDown(self):
        """无参数；检查读取未改变任务库并回收宿主资源。"""
        self.host.server.shutdown()
        self.thread.join(5)
        self.env.stop()
        if self.path.exists():
            self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), self.before)
        self.temp.cleanup()

    def test_all_queries_preserve_fields_and_limits(self):
        """无参数；五种客户端查询经真实 HTTP 保持原字段、类型和数量上限。"""
        self.assertEqual(self.client.active_count(), 1)
        self.assertEqual(self.client.find_by_origin('abc'), ('new', 'running'))
        self.assertIsNone(self.client.find_by_origin('missing'))
        self.assertEqual(self.client.recent_requests(0, limit=1), [(200, 'delivery:abc', '新任务')])
        rows = self.client.updated_between(150, 250)
        self.assertEqual([row['id'] for row in rows], ['new'])
        self.assertEqual(rows[0]['progress'], '步骤')
        self.assertEqual(self.client.progress_count('new'), 2)
        self.assertEqual(self.client.progress_count('missing'), 0)

    def test_missing_database_is_empty_without_creation(self):
        """无参数；尚未产生任务时 Core 返回空结果，查询不新建任务库。"""
        self.path.unlink()
        self.assertEqual(self.client.active_count(), 0)
        self.assertIsNone(self.client.find_by_origin('abc'))
        self.assertEqual(self.client.recent_requests(0), [])
        self.assertEqual(self.client.updated_between(0, 100), [])
        self.assertEqual(self.client.progress_count('new'), 0)
        self.assertFalse(self.path.exists())

    def test_wrong_auth_is_rejected(self):
        """无参数；错误鉴权直接失败，不将不可访问任务状态解释为空闲。"""
        with patch.dict(os.environ, {'CORE_TASK_TEST_KEY': 'wrong'}):
            with self.assertRaisesRegex(RuntimeError, '401'):
                self.client.active_count()

    def test_repeated_query_values_keep_existing_first_value(self):
        """无参数；查询解析保留多值列表，Core 沿原协议使用第一个时间参数。"""
        raw = ServiceTransport(self.cfg).request(
            'GET', '/core/tasks?operation=recent_requests&since=0&since=999999&limit=1')
        self.assertEqual(json.loads(raw)['value'], [[200, 'delivery:abc', '新任务']])

    def test_unknown_operation_and_invalid_time_are_rejected(self):
        """无参数；未知查询与无效时间返回 400，不能执行任意 SQL 或指定路径。"""
        transport = ServiceTransport(self.cfg)
        for query in ('operation=delete', 'operation=recent_requests&since=bad'):
            with self.subTest(query=query), self.assertRaisesRegex(RuntimeError, '400'):
                transport.request('GET', '/core/tasks?' + query)

    def test_real_callers_query_core_without_local_database(self):
        """无参数；五个真实调用方通过 Core HTTP 查询，调用方本地没有任务库。"""
        from maintenance.NightlyMaintenance import NightlyMaintenance
        from rehearsal.RehearsalJournal import RehearsalJournal
        from rehearsal.UsageInference import UsageInference
        from skills.review.TimelineTranscript import _task_rows
        from tools import RunRehearsal

        caller = self.root / 'caller'
        caller.mkdir()
        settings = caller / 'Settings.json'
        settings.write_text('{}', encoding='utf-8')
        self.assertTrue(NightlyMaintenance(caller, settings).busy_state())
        journal = RehearsalJournal(caller, {})
        self.assertEqual(journal.find_task('abc'), ('new', 'running'))
        self.assertEqual(journal.steps('new'), 2)
        rows = UsageInference(caller, {}).task_texts(10 ** 9)
        self.assertEqual([row[0] for row in rows], [200, 100])
        self.assertIn('新任务', rows[0][1])
        self.assertEqual(_task_rows(caller, 150, 250)[0][1], 'task')
        with patch.object(RunRehearsal, 'ROOT', caller):
            self.assertTrue(RunRehearsal.busy())
        self.assertFalse((caller / 'runtime/agentTasks/taskStore.sqlite').exists())

    def test_busy_check_fails_explicitly_when_core_unreachable(self):
        """无参数；主系统状态未知时不把不可用误判为空闲，网络异常向调度传播。"""
        from tools import RunRehearsal
        with patch.dict(os.environ, {'CORE_TASK_TEST_KEY': 'wrong'}):
            with self.assertRaisesRegex(RuntimeError, '401'):
                RunRehearsal.busy()
