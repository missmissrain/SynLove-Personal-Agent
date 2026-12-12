"""功能：验证记忆管理API真实HTTP/串行Worker、重试幂等与文件所有权。
实现：临时时间线/图谱文件、随机端口和独立密钥；不访问用户记忆，不调用模型。
注册参数：无。
"""
import json
import os
import shutil
import subprocess
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kernel.transport.HttpJson import JsonHttpClient
from pluginService.plugins.memory.GraphRepository import GraphRepository
from pluginService.plugins.memory.TimelineRepository import TimelineRepository
from pluginService.plugins.memory.MemoryAdministration import MemoryAdministration
from pluginService.service.PluginService import PluginService


class MemoryAdministrationTests(unittest.TestCase):
    """清空仅在管理入口发生，模型工具和公共RPC不能冒用管理操作。"""

    def setUp(self):
        """无参数；绑定隔离记忆目录，开启真实所属Worker及HTTP。"""
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        config = self.root / 'services.json'
        plugins = {'baseURL': 'http://127.0.0.1:1', 'management': 'external',
                   'timeoutSeconds': 10, 'apiKeyEnv': 'MEMORY_ADMIN_TEST_KEY',
                   'timelineDir': str(self.root / 'timeline'), 'graphDir': str(self.root / 'graph')}
        config.write_text(json.dumps({'version': 1, 'services': {'plugins': plugins}}), encoding='utf-8')
        env = patch.dict(os.environ, {'SYNLOVE_SERVICE_CONFIG': str(config), 'MEMORY_ADMIN_TEST_KEY': 'fixture'})
        env.start()
        self.addCleanup(env.stop)
        folder = self.root / 'pluginService/plugins/memory'
        folder.mkdir(parents=True)
        source = Path(__file__).resolve().parents[1] / 'pluginService/plugins/memory'
        for name in ('Plugin.py', 'plugin.json'):
            (folder / name).write_bytes((source / name).read_bytes())
        self.plugin = PluginService(self.root, port=0)
        plugin_thread = threading.Thread(target=self.plugin.serve_forever, daemon=True)
        plugin_thread.start()
        deadline = time.monotonic() + 5
        while self.plugin.server is None and plugin_thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertIsNotNone(self.plugin.server)
        self.plugin_http = JsonHttpClient('http://127.0.0.1:%d' % self.plugin.server.server_port,
                                          token='fixture')
        self.http = self.plugin_http

        def close_plugin():
            """无参数；关闭测试插件服务。"""
            self.plugin.server.shutdown()
            self.plugin.server.server_close()
            plugin_thread.join(5)

        self.addCleanup(close_plugin)

        self.timeline = TimelineRepository(self.root / 'timeline')
        self.graph = GraphRepository(self.root / 'graph')
        self.graph.ensure_center()
        self.timeline.append_entry({'id': 'fixture', 'role': 'user', 'text': '测试', 'ts': 1000})
        (self.root / 'timeline/keep.png').write_bytes(b'unknown-user-asset')

    def request(self, key, action, target=None):
        """key为稳定请求号；action/target为管理参数，沿原操作ID轮询而不重复提交。"""
        params = {'action': action, **({} if target is None else {'target': target})}
        reply = self.http.request_json('POST', '/v1/memory/admin', {'requestId': key, **params})
        self.assertTrue(reply['ok'])
        return reply['value']

    def test_stats_clear_and_repeated_id_preserve_newer_data(self):
        """真正删除所属文件，重复同ID不重新清空新记录；未知资产保留，图谱中心重建。"""
        stats = self.request('stats', 'stats')
        self.assertEqual(stats['timeline']['entries'], 1)
        self.assertEqual(stats['graph']['people'], 2)
        self.assertGreater(stats['timeline']['bytes'], 0)
        self.assertEqual(stats['timeline']['dir'], 'remote')
        cleared = self.request('clear', 'clear', 'timeline')
        self.assertGreater(cleared['files'], 0)
        self.assertEqual(self.timeline.days(), [])
        self.assertTrue((self.root / 'timeline/keep.png').exists())
        self.timeline.append_entry({'id': 'newer', 'role': 'user', 'text': '新数据', 'ts': 2000})
        self.assertEqual(self.request('clear', 'clear', 'timeline'), cleared)
        self.assertEqual(self.timeline.days()[0]['entries'], 1)
        self.graph.upsert_person({'name': '临时人物'})
        self.request('clear-graph', 'clear', 'graph')
        self.assertEqual(len(self.graph.snapshot()['nodes']), 2)
        self.assertEqual(self.graph.graph_watermark(), {})

    def test_graph_backfill_request_is_owned_and_ack_is_versioned(self):
        """回溯请求只由记忆插件持久化；旧执行回执不得清除后来提交的新请求。"""
        first = self.http.request_json('POST', '/v1/memory/admin',
            {'requestId': 'backfill-first', 'action': 'graph-backfill-request', 'days': 14})['value']
        self.assertEqual(first['days'], 14)
        self.assertFalse(first['fullScan'])
        self.assertEqual(self.request('backfill-status', 'graph-backfill-status')['request'], first)
        second = self.http.request_json('POST', '/v1/memory/admin',
            {'requestId': 'backfill-second', 'action': 'graph-backfill-request',
             'days': 30, 'fullScan': True})['value']
        self.assertNotEqual(first['id'], second['id'])
        stale = self.http.request_json('POST', '/v1/memory/admin',
            {'requestId': 'backfill-stale-ack', 'action': 'graph-backfill-ack', 'id': first['id']})['value']
        self.assertFalse(stale['acknowledged'])
        self.assertEqual(self.request('backfill-status-2', 'graph-backfill-status')['request'], second)
        done = self.http.request_json('POST', '/v1/memory/admin',
            {'requestId': 'backfill-final-ack', 'action': 'graph-backfill-ack', 'id': second['id']})['value']
        self.assertTrue(done['acknowledged'])
        self.assertIsNone(self.request('backfill-status-3', 'graph-backfill-status')['request'])

    def test_legacy_backfill_marker_migrates_through_memory_http(self):
        """显式旧文件先校验再经真实 HTTP 迁移，成功后归档，运行期不再读取旧目录。"""
        from tools.MigrateGraphBackfill import MigrateGraphBackfill

        config = self.root / 'services.json'
        data = json.loads(config.read_text(encoding='utf-8'))
        data['services']['plugins']['baseURL'] = self.plugin_http.base
        config.write_text(json.dumps(data), encoding='utf-8')
        marker = self.root / 'graph-backfill.request'
        marker.write_text('{"days": 21, "full_scan": true}', encoding='utf-8')
        migration = MigrateGraphBackfill(self.root)
        self.assertFalse(migration.run(marker, dry_run=True)['migrated'])
        self.assertTrue(marker.exists())
        result = migration.run(marker)
        self.assertTrue(result['migrated'])
        self.assertFalse(marker.exists())
        self.assertTrue(Path(result['archive']).is_file())
        pending = self.request('legacy-status', 'graph-backfill-status')['request']
        self.assertEqual((pending['days'], pending['fullScan'], pending['id']),
                         (21, True, result['requestId']))

    def test_reset_tool_uses_memory_admin_and_preserves_unknown_files(self):
        """运维清理通过真实插件 HTTP；试运行不删，重复操作号不清新记录。"""
        from tools import reset_weixin_state
        config = self.root / 'services.json'
        data = json.loads(config.read_text(encoding='utf-8'))
        data['services']['plugins']['baseURL'] = self.plugin_http.base
        config.write_text(json.dumps(data), encoding='utf-8')
        with patch.object(reset_weixin_state, 'ROOT', self.root), \
             patch.object(reset_weixin_state, 'FactsClient') as facts:
            facts.return_value.maintain_weixin.return_value = {}
            self.assertEqual(reset_weixin_state.main(['--dry-run', '--purge-memory']), 0)
            self.assertEqual(self.timeline.days()[0]['entries'], 1)
            self.assertEqual(reset_weixin_state.main(['--purge-memory', '--request-id', 'fixture-reset']), 0)
            self.assertEqual(self.timeline.days(), [])
            self.assertTrue((self.root / 'timeline/keep.png').exists())
            self.timeline.append_entry({'id': 'newer', 'role': 'user', 'text': '新记录', 'ts': 2000})
            self.assertEqual(reset_weixin_state.main(['--purge-memory', '--request-id', 'fixture-reset']), 0)
            self.assertEqual(self.timeline.days()[0]['entries'], 1)

    def test_reset_tool_checks_memory_service_before_facts_cleanup(self):
        """记忆服务不可达时拒绝开始清理事实账本，避免无预检的部分清空。"""
        from tools import reset_weixin_state
        with patch.object(reset_weixin_state, 'MemoryClient', side_effect=RuntimeError('offline')), \
             patch.object(reset_weixin_state, 'FactsClient') as facts:
            self.assertEqual(reset_weixin_state.main(['--purge-memory']), 1)
            facts.assert_not_called()

    def test_management_is_not_a_model_tool_or_public_rpc_method(self):
        """MCP发现不含管理工具；公共RPC、错误令牌、跨源和错误消息形状不能清空。"""
        tools = self.plugin.mcp.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})['result']['tools']
        self.assertFalse(any(tool['name'] in ('admin', 'memory_admin', 'memory_clear') for tool in tools))
        body = {'requestId': 'denied', 'action': 'clear', 'target': 'timeline'}
        for path, data, token, headers, expected in [
            ('/v1/memory/admin', body, 'wrong', {}, 401),
            ('/v1/memory/admin', body, 'fixture', {'Origin': 'http://untrusted.invalid'}, 403),
            ('/v1/memory/admin', [], 'fixture', {}, 400),
            ('/v1/memory/admin', {'action': 'clear', 'target': 'timeline'}, 'fixture', {}, 400)]:
            status, _ = self.http.request_response('POST', path, json.dumps(data).encode(),
                token=token, headers={'Content-Type': 'application/json', **headers}, accept_errors=True)
            self.assertEqual(status, expected)
        self.assertEqual(self.timeline.days()[0]['entries'], 1)

    def test_invalid_target_or_same_name_directory_never_deletes_known_files(self):
        """拒绝任意路径、类型和同名目录；预检失败时不先删除前面匹配的文件。"""
        admin = MemoryAdministration(self.timeline, self.graph)
        for body in ({'action': 'clear', 'target': '../outside'}, {'action': 'clear', 'target': 'timeline', 'path': '/'}, []):
            with self.assertRaises(ValueError):
                admin.handle(body)
        (self.root / 'timeline/index.json').mkdir()
        with self.assertRaises(ValueError):
            admin.handle({'action': 'clear', 'target': 'timeline'})
        self.assertEqual(self.timeline.read_day('1970-01-01')['entries'][0]['id'], 'fixture')

    def test_real_typescript_source_and_built_management_clients(self):
        """运行TS源码和构建JS客户端，管理和旧工具RPC共用操作回执协议。"""
        root = Path(__file__).resolve().parents[1]
        for mode in ('source', 'built'):
            result = subprocess.run([shutil.which('node'), '--no-warnings',
                str(root / 'tests/MemoryAdministrationFixture.mjs'), self.plugin_http.base, mode],
                cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout), {'ok': True, 'mode': mode})
