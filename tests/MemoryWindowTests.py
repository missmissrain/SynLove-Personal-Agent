"""功能：验证记忆时间窗与摘要的真实 HTTP/Worker 查询及跨服务调用。
实现：临时记忆文件与本地认证服务；不读私人数据、不调用模型。
注册参数：无，服务使用随机回环端口。
"""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from pluginService.client.MemoryClient import MemoryClient
from pluginService.service.PluginService import PluginService


class MemoryWindowTests(unittest.TestCase):
    """保证查询不截断旧日期，不改变时间与图谱评分素材。"""

    def setUp(self):
        """无参数；建立101天旧格式记忆和独立调用方目录。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.days = self.root / 'timeline/days'
        self.days.mkdir(parents=True)
        self.graph = self.root / 'graph'
        self.graph.mkdir()
        self.summary = '主人常用微信和钉钉。\n原摘要保持不变。'
        (self.graph / 'graph.md').write_text(self.summary, encoding='utf-8')
        self.entries = []
        for index in range(101):
            day = str(date(2020, 1, 1) + timedelta(days=index))
            entry = {'id': str(index), 'ts': index * 1000, 'role': 'user', 'text': '微信' + str(index)}
            self.entries.append(entry)
            (self.days / (day + '.jsonl')).write_text(
                'invalid\n' + json.dumps(entry, ensure_ascii=False) + '\n', encoding='utf-8')
        self.before = self._hashes()
        self.config = self.root / 'Services.json'
        plugins = {'baseURL': 'http://127.0.0.1:1', 'management': 'external',
                   'apiKeyEnv': 'MEMORY_WINDOW_TEST_KEY', 'timeoutSeconds': 10,
                   'timelineDir': str(self.days.parent), 'graphDir': str(self.graph),
                   'notebookDir': str(self.root / 'notebook')}
        self.config.write_text(json.dumps({'version': 1, 'services': {'plugins': plugins}}), encoding='utf-8')
        self.env = patch.dict(os.environ, {'MEMORY_WINDOW_TEST_KEY': 'fixture',
                                          'SYNLOVE_SERVICE_CONFIG': str(self.config)})
        self.env.start()
        source = Path(__file__).resolve().parents[1] / 'pluginService/plugins/memory'
        folder = self.root / 'pluginService/plugins/memory'
        folder.mkdir(parents=True)
        for name in ('Plugin.py', 'plugin.json'):
            (folder / name).write_bytes((source / name).read_bytes())
        self.plugin = PluginService(self.root, port=0)
        self.plugin_thread = threading.Thread(target=self.plugin.serve_forever, daemon=True)
        self.plugin_thread.start()
        for _ in range(500):
            if self.plugin.server:
                break
            time.sleep(.01)
        self.assertIsNotNone(self.plugin.server)
        plugins['baseURL'] = 'http://127.0.0.1:%d' % self.plugin.server.server_port
        self.config.write_text(json.dumps({'version': 1, 'services': {'plugins': plugins}}), encoding='utf-8')
        self.client = MemoryClient(root=self.root)
        self.caller = self.root / 'caller'
        self.caller.mkdir()

    def _hashes(self):
        """无参数；记录所属记忆文件哈希，检查所有查询均为只读。"""
        return {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                for folder in (self.days, self.graph) for path in folder.glob('*') if path.is_file()}

    def test_probe_notebook_uses_public_mcp_without_body_in_report(self):
        """无参数；探针跨真实插件 HTTP 读取记事簿，只输出条数，不含正文或影子文件。"""
        from verification.Probes.MemoryProbe import MemoryProbe
        self.client.call('notebook_call', {'operation': 'notebook_append', 'params': {
            'title': 'fixture-private-title', 'summary': 'fixture-private-summary'}})
        probe = MemoryProbe(self.caller, None, {})
        records = probe.run(only='memory-notebook')
        self.assertEqual(len(records), 1)
        self.assertTrue(records[0].ok)
        self.assertEqual(records[0].evidence, {'count': 1})
        self.assertNotIn('fixture-private', json.dumps(records[0].to_dict()))
        self.assertFalse((self.caller / 'runtime').exists())

    def tearDown(self):
        """无参数；回收服务与 Worker，核对源文件未改动。"""
        self.plugin.server.shutdown()
        self.plugin_thread.join(5)
        self.plugin.server.server_close()
        self.env.stop()
        self.assertEqual(self._hashes(), self.before)
        self.temp.cleanup()

    def test_all_dates_and_pages_preserve_order(self):
        """无参数；超过100个日期的历史记录完整返回，首尾与原有文件顺序一致。"""
        self.assertEqual(list(self.client.read_entries(0)), self.entries)
        self.assertEqual(list(self.client.read_entries(1000, 3000)), self.entries[1:3])
        self.assertEqual(list(self.client.read_entries(999999)), [])

    def test_graph_summary_is_opt_in(self):
        """无参数；旧快照字段不变，显式摘要与原文件逐字一致。"""
        self.assertEqual(self.client.call('graph_snapshot', {}), {'nodes': [], 'edges': []})
        self.assertEqual(self.client.call('graph_snapshot', {'includeSummary': True})['summary'], self.summary)

    def test_date_pages_and_metadata_use_consistent_contract(self):
        """无参数；日期索引可翻页到第101天，元数据与日明细保持同口径及原字段兼容。"""
        first = self.client.call('memory_days', {'limit': 100})['days']
        last = self.client.call('memory_days', {'limit': 100, 'offset': 100})['days']
        self.assertEqual(len(first), 100)
        self.assertEqual(len(last), 1)
        self.assertEqual(last[0]['date'], '2020-01-01')
        self.assertEqual(first[0]['last_ts'], first[0]['lastTs'])
        self.assertEqual(first[0]['last_ts'], 100000)
        self.assertEqual(first[0]['user_entries'], 1)
        self.assertEqual(first[0]['timezone'], 'Asia/Shanghai')
        day = self.client.call('memory_read', {'date': first[0]['date'], 'includeEntries': False})
        self.assertEqual(day['entries'], [])
        self.assertEqual(day['meta'], {key: value for key, value in first[0].items() if key != 'lastTs'})

    def test_harness_reads_all_date_pages_in_source_and_build(self):
        """无参数；真实Harness源码与产物均消费101天分页，日期顺序和统计不截断。"""
        root = Path(__file__).resolve().parents[1]
        for mode in ('source', 'built'):
            result = subprocess.run([shutil.which('node'), '--no-warnings',
                                     str(root / 'tests/PluginMemoryClientFixture.mjs'),
                                     'http://127.0.0.1:%d' % self.plugin.server.server_port,
                                     mode, 'pagination'], cwd=root,
                                    capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, mode + ': ' + result.stdout + result.stderr)

    def test_invalid_window_and_auth_fail_explicitly(self):
        """无参数；非法时间窗、路径注入与错误认证都失败，不伪装成无记忆。"""
        for args in ({'since': 2, 'until': 1}, {'since': 0, 'offset': -1},
                     {'since': 0, 'limit': 101}, {'since': 0, 'directory': '../caller'}):
            with self.subTest(args=args), self.assertRaises(RuntimeError):
                self.client.call('memory_read_window', args)
        with patch.dict(os.environ, {'MEMORY_WINDOW_TEST_KEY': 'wrong'}):
            with self.assertRaisesRegex(RuntimeError, '401'):
                list(MemoryClient(root=self.root).read_entries(0))

    def test_real_callers_without_local_memory(self):
        """无参数；预演和技能真实调用方读取远端素材，保留评分、角色过滤与时间窗口。"""
        from rehearsal.UsageInference import UsageInference
        from skills.review.TimelineTranscript import timeline_transcript
        inference = UsageInference(self.caller, {'appCatalog': [{'name': '微信'}]})
        with patch('rehearsal.UsageInference.time.time', return_value=200):
            rows = inference.timeline_texts(1)
        expected = [(entry['ts'], entry['text']) for entry in self.entries]
        self.assertEqual(rows, expected)
        self.assertEqual(inference.graph_text(), self.summary)
        self.assertEqual(inference.score(rows, self.summary, 1), inference.score(expected, self.summary, 1))
        with patch('skills.review.TimelineTranscript._task_rows', return_value=[]):
            result = timeline_transcript(self.caller, 1000, 3000)
        self.assertEqual(result['turns'], 2)
        self.assertEqual(result['start_ts'], 1000)
        self.assertEqual(result['end_ts'], 2000)
        self.assertIn('微信1', result['text'])
        self.assertNotIn('微信3', result['text'])
        self.assertFalse((self.caller / 'runtime').exists())

    def test_caller_errors_do_not_fall_back_to_local_memory(self):
        """无参数；服务失败不回读旧文件或把未知状态解释成空素材。"""
        from rehearsal.UsageInference import UsageInference
        from skills.review.TimelineTranscript import timeline_transcript
        with patch.dict(os.environ, {'MEMORY_WINDOW_TEST_KEY': 'wrong'}):
            for query in (lambda: UsageInference(self.caller, {}).timeline_texts(1),
                          lambda: UsageInference(self.caller, {}).graph_text(),
                          lambda: timeline_transcript(self.caller, 0, 1000)):
                with self.assertRaisesRegex(RuntimeError, '401'):
                    query()

    def test_review_entry_uses_remote_memory_without_local_timeline(self):
        """无参数；完整复盘入口不再因本地缺少时间线目录而跳过远端记忆。"""
        from skills.config.configLoader import skillReviewConfig
        from skills.skillReviewService import run_once
        stamp = int(time.time() * 1000) - 1000
        records = [
            {'ts': stamp, 'role': 'user', 'text': '实际远端对话素材'},
            {'ts': stamp + 1, 'role': 'assistant', 'text': '远端答复'},
            {'ts': stamp + 2, 'role': 'rehearsal', 'text': '不应进入真实技能的预演'}]
        (self.days / '2026-12-07.jsonl').write_text(
            ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in records), encoding='utf-8')
        self.before = self._hashes()
        cfg = skillReviewConfig(self.caller)
        with patch('skills.skillReviewService.ROOT', self.caller), patch(
                'skills.review.TimelineTranscript._task_rows', return_value=[]), patch(
                'skills.skillReviewService.skillReviewer') as reviewer:
            reviewer.return_value.review.return_value = {'saved': [], 'staged': [], 'summary': 'Nothing to save.'}
            result = run_once(cfg, notify=False)
        self.assertTrue(result['ok'])
        transcript = reviewer.return_value.review.call_args.args[0]
        self.assertEqual(transcript['turns'], 1)
        self.assertIn('实际远端对话素材', transcript['text'])
        self.assertIn('远端答复', transcript['text'])
        self.assertNotIn('不应进入', transcript['text'])
        self.assertFalse((self.caller / 'runtime/dsh/timeline').exists())

    def test_rehearsal_journal_writes_owner_and_retries_idempotently(self):
        """无参数；预演记账经真实服务追加，重复请求不重复计数，独立角色不会进入技能素材。"""
        from rehearsal.RehearsalJournal import RehearsalJournal
        from skills.review.TimelineTranscript import timeline_transcript
        journal = RehearsalJournal(self.caller, {})
        stamp = int(time.time() * 1000)
        self.assertTrue(journal.append_timeline('预演结果', stamp))
        self.assertFalse(journal.append_timeline('预演结果', stamp))
        day = time.strftime('%Y-%m-%d', time.localtime(stamp / 1000))
        entries = self.client.call('memory_read', {'date': day})['entries']
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['role'], 'rehearsal')
        index = json.loads((self.days.parent / 'index.json').read_text(encoding='utf-8'))['days'][day]
        self.assertEqual(index['entries'], 1)
        self.assertEqual(index['rehearsal_entries'], 1)
        self.assertEqual(index['user_entries'], 0)
        with patch('skills.review.TimelineTranscript._task_rows', return_value=[]):
            self.assertIsNone(timeline_transcript(self.caller, stamp, stamp + 1))
        self.assertFalse((self.caller / 'runtime/dsh/timeline').exists())
        after = self._hashes()
        self.assertTrue(all(after[key] == value for key, value in self.before.items()))
        self.before = after

    def test_index_failure_can_be_repaired_without_duplicate_entry(self):
        """无参数；正文已落盘但索引写入失败时明确报错，同ID重试修复索引且不重复正文。"""
        from rehearsal.RehearsalJournal import RehearsalJournal
        journal = RehearsalJournal(self.caller, {})
        stamp = int(time.time() * 1000)
        index = self.days.parent / 'index.json'
        index.mkdir()
        with self.assertRaises(RuntimeError):
            journal.append_timeline('待恢复预演', stamp)
        index.rmdir()
        self.assertFalse(journal.append_timeline('待恢复预演', stamp))
        day = time.strftime('%Y-%m-%d', time.localtime(stamp / 1000))
        self.assertEqual(len(self.client.call('memory_read', {'date': day})['entries']), 1)
        self.assertEqual(json.loads(index.read_text(encoding='utf-8'))['days'][day]['rehearsal_entries'], 1)
        after = self._hashes()
        self.assertTrue(all(after[key] == value for key, value in self.before.items()))
        self.before = after
