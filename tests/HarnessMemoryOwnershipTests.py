"""功能：验证删除Harness本地记忆仓储后的真实调用与旧格式数据行为。
实现：临时所属仓储、真实Node构造/HTTP/Worker；模型为注入函数，禁止外网请求。
注册参数：无；Node依赖按backend锁文件安装，源码和构建产物各运行一次。
"""
import hashlib
import json
import os
import shutil
import subprocess
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pluginService.plugins.memory.GraphRepository import GraphRepository
from pluginService.plugins.memory.TimelineRepository import TimelineRepository
from pluginService.plugins.memory.JsonLines import JsonLines


class HarnessMemoryOwnershipTests(unittest.TestCase):
    """真实入口、旧文件的ID/证据/水位与大量日期查询都必须保留。"""

    def test_old_graph_ids_aliases_evidence_and_watermark_are_preserved(self):
        """旧我节点原地迁移，别名查询不改正名，显式改名保留旧称呼，复合水位不回退。"""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            graph = GraphRepository(root)
            JsonLines.write(root / 'nodes.jsonl', [{'id': 'p7', 'name': '我', 'status': 'unknown', 'notes': '旧画像'},
                {'id': 'p9', 'name': '欣爱'}])
            (root / 'index.json').write_text(json.dumps({'last_person_seq': 99, 'last_update_ms': 10,
                                                       'last_update_ids': ['old']}), encoding='utf-8')
            graph.ensure_center()
            user = next(row for row in graph.snapshot()['nodes'] if row['name'] == '主人')
            self.assertEqual((user['id'], user['notes']), ('p7', '旧画像'))
            self.assertIn('我', user['aliases'])
            evidence = {'date': '2020-01-01', 'note': '真实对话'}
            user = graph.upsert_person({'name': '我', 'aliases': ['用户'], 'contacts': ['A'], 'evidence': evidence})
            self.assertEqual(user['name'], '主人')
            user = graph.upsert_person({'id': 'p7', 'name': '老板', 'contacts': ['B'], 'evidence': evidence})
            self.assertEqual(user['contacts'], ['A', 'B'])
            self.assertEqual(user['sources'], [evidence])
            self.assertIn('主人', user['aliases'])
            graph.ensure_center()
            self.assertEqual(len(graph.snapshot()['nodes']), 2)
            graph.upsert_edge({'from': '欣爱', 'to': '我', 'label': '老板', 'kind': 'address', 'evidence': evidence})
            edges = [row for row in graph.snapshot()['edges'] if row['from'] == 'p9' and row['to'] == 'p7']
            self.assertEqual(len(edges), 1)
            self.assertEqual(edges[0]['previous_labels'], ['主人'])
            self.assertEqual(edges[0]['sources'], [evidence])
            self.assertEqual(graph.graph_watermark(), {'ts': 10, 'ids': ['old']})
            self.assertEqual(graph.graph_watermark({'ts': 10, 'ids': ['later']}), {'ts': 10, 'ids': ['old', 'later']})
            self.assertEqual(graph.graph_watermark({'ts': 9, 'ids': []}), {'ts': 10, 'ids': ['old', 'later']})

    def test_all_dates_search_filters_and_read_only_source_hashes(self):
        """超过100天仍可搜索旧日，过滤发生在limit前；读取和旧游标适配不重写历史文件。"""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            days = root / 'days'
            days.mkdir()
            timeline = TimelineRepository(root)
            for index in range(105):
                day = str(date(2020, 1, 1) + timedelta(days=index))
                JsonLines.write(days / (day + '.jsonl'), [{'id': str(index), 'ts': index * 1000,
                    'role': 'user', 'text': '检索词', 'user_id': 'a' if index == 0 else 'b', 'session_id': 's'}])
            before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in days.iterdir()}
            hits = timeline.search('检索词', 1, user='a')
            self.assertEqual(hits[0]['date'], '2020-01-01')
            self.assertEqual(timeline.search('检索词', 1, start='2020-02-01', end='2020-02-02')[0]['date'], '2020-02-02')
            self.assertEqual(before, {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in days.iterdir()})

    def test_append_after_corrupt_jsonl_keeps_old_and_new_records(self):
        """无参数；验证坏编码和无换行截断记录不会影响其他有效记录。"""
        with TemporaryDirectory() as folder:
            timeline = TimelineRepository(folder)
            day = '2026-12-15'
            first = {'id': 'before', 'date': day, 'ts': 1000, 'role': 'user', 'text': '旧记录'}
            self.assertTrue(timeline.append_entry(first))
            path = Path(folder) / 'days' / (day + '.jsonl')
            original = path.read_bytes() + b'\xffbroken\n{"id":"truncated"'
            path.write_bytes(original)
            self.assertTrue(timeline.append_entry({**first, 'id': 'after'}))
            self.assertEqual([row['id'] for row in timeline.read_day(day)['entries']], ['before', 'after'])
            self.assertTrue(path.read_bytes().startswith(original + b'\n'))

    def test_thousand_entry_idempotency_and_default_reasoning_policy(self):
        """千条追加及重放无丢失重复；默认不新增推理文本，显式保留开关仍可使用。"""
        with TemporaryDirectory() as folder, patch.dict(os.environ, {'DSH_TIMELINE_PERSIST_REASONING': '0'}):
            timeline = TimelineRepository(folder)
            for index in range(1000):
                item = {'id': str(index), 'ts': 1000, 'role': 'user', 'text': '测试', 'reasoning': '不保留'}
                self.assertTrue(timeline.append_entry(item))
                self.assertFalse(timeline.append_entry(item))
            rows = timeline.read_day('1970-01-01')['entries']
            self.assertEqual(len(rows), 1000)
            self.assertFalse(any('reasoning' in row for row in rows))

    def test_real_harness_source_and_built_use_owned_memory_only(self):
        """实际构造连接器并运行共享QQ、管理、摘要失败恢复和图谱同毫秒游标，不造本地记忆目录。"""
        from MemoryAdministrationTests import MemoryAdministrationTests
        root = Path(__file__).resolve().parents[1]
        for mode in ('source', 'built'):
            with self.subTest(mode=mode):
                fixture = MemoryAdministrationTests()
                fixture.setUp()
                try:
                    home = fixture.root / 'caller'
                    (home / 'prompts').mkdir(parents=True)
                    shutil.copy2(root / 'prompts/GraphProfile.md', home / 'prompts/GraphProfile.md')
                    from channels.GatewayService import GatewayService
                    private = fixture.root / 'config/channels'
                    private.mkdir(parents=True, exist_ok=True)
                    (private / 'WeixinSecrets.json').write_text(
                        json.dumps({'weixin': {'token': 'fixture-owned-only'}}), encoding='utf-8')
                    gateway = GatewayService(fixture.root, port=0,
                                             notification_config={'apiKeyEnv': 'MEMORY_ADMIN_TEST_KEY'}).start()
                    fixture.addCleanup(gateway.connectors.close)
                    fixture.addCleanup(lambda: gateway.server.server_close() if gateway.server else None)
                    fixture.addCleanup(lambda: gateway.server.shutdown() if gateway.server else None)
                    import time
                    deadline = time.monotonic() + 5
                    while gateway.server is None and time.monotonic() < deadline:
                        time.sleep(.01)
                    self.assertIsNotNone(gateway.server)
                    channel_base = 'http://127.0.0.1:%d/v1/connectors' % gateway.server.server_port
                    env = {**os.environ, 'DSH_WEIXIN_WORKSPACE': str(home),
                           'DSH_TIMELINE_PERSIST_REASONING': '0',
                           'GEMMA_LOCAL_BASE_URL': fixture.http.base + '/v1',
                           'DSH_GEMMA_MODEL': 'fixture-memory-model',
                           'SYNLOVE_MODELHUB_BASE_URL': fixture.http.base,
                           'OPENCODE_SERVER_URL': fixture.http.base + '/v1'}
                    result = subprocess.run([shutil.which('node'), '--no-warnings', '--experimental-transform-types',
                        str(root / 'tests/HarnessMemoryOwnershipFixture.mjs'), fixture.plugin_http.base, mode, str(home), channel_base],
                        cwd=root, env=env, capture_output=True, text=True, encoding='utf-8', timeout=90)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(json.loads(result.stdout), {'ok': True, 'mode': mode})
                finally:
                    fixture.doCleanups()
