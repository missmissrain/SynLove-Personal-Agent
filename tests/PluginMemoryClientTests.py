"""功能：验证 Harness 记忆客户端真实接入插件 MCP 和受控管理入口。
实现：临时记忆目录、真实 HTTP、Node 源码及构建产物；不接触生产数据。
注册参数：无；使用本机随机端口和一次性鉴权值。
"""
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

from kernel.transport.HttpJson import JsonHttpClient
from pluginService.service.PluginService import PluginService
from pluginService.service.PluginMcpBridge import PluginMcpBridge


class PluginMemoryClientTests(unittest.TestCase):
    """真实跨语言业务调用、鉴权与管理操作幂等。"""

    def test_harness_source_and_built_use_plugin_mcp(self):
        """无参数；Node 源码及构建产物经插件 MCP 完成分页、读写、统计及错误传播。"""
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            memory = root / 'pluginService/plugins/memory'
            memory.mkdir(parents=True)
            for name in ('Plugin.py', 'plugin.json'):
                (memory / name).write_bytes((source / 'pluginService/plugins/memory' / name).read_bytes())
            days = root / 'timeline/days'
            days.mkdir(parents=True)
            for index in range(101):
                day = str(date(2020, 1, 1) + timedelta(days=index))
                (days / (day + '.jsonl')).write_text(json.dumps({
                    'id': str(index), 'ts': index * 1000, 'role': 'user', 'text': '旧记录'},
                    ensure_ascii=False) + '\n', encoding='utf-8')
            config = root / 'services.json'
            config.write_text(json.dumps({'version': 1, 'services': {
                'plugins': {'baseURL': 'http://127.0.0.1:1', 'management': 'external',
                            'apiKeyEnv': 'SYNLOVE_PLUGINS_API_KEY', 'timeoutSeconds': 10,
                            'timelineDir': str(root / 'timeline'), 'graphDir': str(root / 'graph')},
                'memory': {'baseURL': 'http://127.0.0.1:1/v1', 'management': 'external',
                           'timelineDir': str(root / 'wrongTimeline'),
                           'graphDir': str(root / 'wrongGraph')}
            }}), encoding='utf-8')
            with patch.dict(os.environ, {'SYNLOVE_SERVICE_CONFIG': str(config),
                                         'SYNLOVE_PLUGINS_API_KEY': 'fixture'}):
                service = PluginService(root, port=0)
                thread = threading.Thread(target=service.serve_forever, daemon=True)
                thread.start()
                try:
                    deadline = time.monotonic() + 5
                    while service.server is None and time.monotonic() < deadline:
                        time.sleep(.01)
                    self.assertIsNotNone(service.server)
                    base = 'http://127.0.0.1:%d' % service.server.server_port
                    for mode in ('source', 'built'):
                        result = subprocess.run([shutil.which('node'), '--no-warnings',
                            str(source / 'tests/PluginMemoryClientFixture.mjs'), base, mode,
                            'normal', str(root)],
                            cwd=source, capture_output=True, text=True, encoding='utf-8', timeout=40)
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                        self.assertEqual(json.loads(result.stdout), {'ok': True, 'mode': mode})
                    now = int(time.time() * 1000)
                    day = date.today().isoformat()
                    (days / (day + '.jsonl')).write_text('\n'.join(json.dumps(row, ensure_ascii=False) for row in (
                        {'id': 'recent-user', 'ts': now - 1, 'role': 'user',
                         'text': '请记住这条消息', 'channel': 'qq'},
                        {'id': 'recent-assistant', 'ts': now, 'role': 'assistant',
                         'text': '好的，我记住了', 'channel': 'qq'},
                        {'id': 'recent-system', 'ts': now, 'role': 'user',
                         'text': 'Time sampled while preparing turn'},
                    )) + '\n', encoding='utf-8')
                    configured = json.loads(config.read_text(encoding='utf-8'))
                    configured['services']['plugins']['baseURL'] = base
                    config.write_text(json.dumps(configured), encoding='utf-8')
                    bridge = PluginMcpBridge('history', root)
                    found = bridge.handle({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})['result']['tools']
                    self.assertEqual({item['name'] for item in found}, {'memory_recent', 'memory_search'})
                    recent = bridge.handle({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                                            'params': {'name': 'memory_recent',
                                                       'arguments': {'days': 1, 'channel': 'qq'}}})
                    self.assertIn('好的，我记住了', recent['result']['content'][0]['text'])
                    self.assertNotIn('Time sampled', recent['result']['content'][0]['text'])
                    search = bridge.handle({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                                            'params': {'name': 'memory_search',
                                                       'arguments': {'days': 1, 'query': '记住 消息'}}})
                    self.assertIn('请记住这条消息', search['result']['content'][0]['text'])
                    raw = PluginMcpBridge('memory', root).handle({
                        'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
                        'params': {'name': 'memory_search', 'arguments': {'keyword': '记住'}}})
                    self.assertIn('hits', raw['result']['structuredContent'])
                    client = JsonHttpClient(base, token='fixture')
                    params = {'requestId': 'clear-once', 'action': 'clear', 'target': 'timeline'}
                    first = client.request_json('POST', '/v1/memory/admin', params)['value']
                    self.assertGreater(first['files'], 0)
                    (days / '1970-01-01.jsonl').write_text('newer\n', encoding='utf-8')
                    second = client.request_json('POST', '/v1/memory/admin', params)['value']
                    self.assertEqual(second, first)
                    self.assertTrue((days / '1970-01-01.jsonl').exists())
                finally:
                    if service.server:
                        service.server.shutdown()
                        service.server.server_close()
                    thread.join(5)
