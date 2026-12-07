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

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import JsonHttpClient
from microServices.ServiceHost import ServiceHost
from pluginService.plugins.memory.GraphRepository import GraphRepository
from pluginService.plugins.memory.TimelineRepository import TimelineRepository
from pluginService.plugins.memory.MemoryAdministration import MemoryAdministration


class MemoryAdministrationTests(unittest.TestCase):
    """清空仅在管理入口发生，模型工具和公共RPC不能冒用管理操作。"""

    def setUp(self):
        """无参数；绑定隔离记忆目录，开启真实所属Worker及HTTP。"""
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        config = self.root / 'services.json'
        cfg = {'baseURL': 'http://127.0.0.1:1/v1', 'management': 'external', 'timeoutSeconds': 10,
               'apiKeyEnv': 'MEMORY_ADMIN_TEST_KEY', 'timelineDir': str(self.root / 'timeline'),
               'graphDir': str(self.root / 'graph')}
        config.write_text(json.dumps({'version': 1, 'services': {'memory': cfg}}), encoding='utf-8')
        env = patch.dict(os.environ, {'SYNLOVE_SERVICE_CONFIG': str(config), 'MEMORY_ADMIN_TEST_KEY': 'fixture'})
        env.start()
        self.addCleanup(env.stop)
        self.host = ServiceHost('memory', ServiceCatalog(config), self.root)
        thread = threading.Thread(target=self.host.serve, args=('127.0.0.1', 0), daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        while self.host.server is None and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertIsNotNone(self.host.server)
        self.http = JsonHttpClient('http://127.0.0.1:%d' % self.host.server.server_port, token='fixture')

        def close():
            """无参数；只关闭本测试HTTP、Worker与实例锁。"""
            self.host.server.shutdown()
            thread.join(5)
            self.host.close()

        self.addCleanup(close)
        self.timeline = TimelineRepository(self.root / 'timeline')
        self.graph = GraphRepository(self.root / 'graph')
        self.graph.ensure_center()
        self.timeline.append_entry({'id': 'fixture', 'role': 'user', 'text': '测试', 'ts': 1000})
        (self.root / 'timeline/keep.png').write_bytes(b'unknown-user-asset')

    def request(self, key, action, target=None):
        """key为稳定请求号；action/target为管理参数，沿原操作ID轮询而不重复提交。"""
        params = {'action': action, **({} if target is None else {'target': target})}
        body = {'requestId': key, 'message': {'jsonrpc': '2.0', 'id': 1,
                'method': 'service/admin', 'params': params}}
        operation = self.http.request_json('POST', '/v1/admin', body)
        deadline = time.monotonic() + 15
        while operation['state'] == 'running' and time.monotonic() < deadline:
            time.sleep(.03)
            operation = self.http.request_json('GET', '/v1/operations/' + key)
        self.assertEqual(operation['state'], 'done', operation)
        return operation['result']['result']['structuredContent']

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

    def test_management_is_not_a_model_tool_or_public_rpc_method(self):
        """MCP发现不含管理工具；公共RPC、错误令牌、跨源和错误消息形状不能清空。"""
        tools = self.host.tool_catalog()['tools']
        self.assertFalse(any(tool['name'] in ('admin', 'memory_admin', 'memory_clear') for tool in tools))
        body = {'requestId': 'denied', 'message': {'method': 'service/admin', 'params': {'action': 'clear', 'target': 'timeline'}}}
        for path, data, token, headers, expected in [
            ('/v1/rpc', body, 'fixture', {}, 400),
            ('/v1/admin', body, 'wrong', {}, 401),
            ('/v1/admin', body, 'fixture', {'Origin': 'http://untrusted.invalid'}, 403),
            ('/v1/admin', {'message': []}, 'fixture', {}, 400),
            ('/v1/admin', {'message': {'method': 'tools/call'}}, 'fixture', {}, 400)]:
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
                str(root / 'tests/MemoryAdministrationFixture.mjs'), self.http.base + '/v1', mode],
                cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads(result.stdout), {'ok': True, 'mode': mode})
