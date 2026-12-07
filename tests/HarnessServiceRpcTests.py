"""功能：验证真实Harness TypeScript客户端到Python所属服务的完整异步RPC。
实现：Node运行源码客户端，真实HTTP/Worker和临时存储；无外部模型或用户数据。
注册参数：无；Node须支持TypeScript类型剥离。
"""

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from kernel.registry.ServiceCatalog import ServiceCatalog
from microServices.ServiceHost import ServiceHost


class HarnessServiceRpcTests(unittest.TestCase):
    """检查真实协议的操作ID、轮询完成及业务读写结果。"""

    def test_memory_and_state_clients_use_real_operation_protocol(self):
        """无参数；记忆、微信与QQ客户端逐一执行写读、轮询及超时，不用假HTTP掩盖字段不匹配。"""
        root = Path(__file__).resolve().parents[1]
        for name in ('memory', 'state', 'qqstate'):
            with self.subTest(service=name), tempfile.TemporaryDirectory() as temp:
                folder = Path(temp)
                if name == 'memory':
                    days = folder / 'timeline/days'
                    days.mkdir(parents=True)
                    for index in range(1, 5):
                        entry = {'id': 'seed-%d' % index, 'ts': index * 1000,
                                 'role': 'user', 'text': '旧日期素材'}
                        (days / ('2020-01-0%d.jsonl' % index)).write_text(
                            json.dumps(entry, ensure_ascii=False) + '\n', encoding='utf-8')
                config = folder / 'Services.json'
                cfg = {'baseURL': 'http://127.0.0.1:1/v1', 'management': 'external',
                       'timeoutSeconds': 15, 'apiKeyEnv': 'HARNESS_RPC_TEST_KEY',
                       'dataDir': str(folder / 'service'), 'databasePath': str(folder / 'state.sqlite'),
                       'timelineDir': str(folder / 'timeline'), 'graphDir': str(folder / 'graph')}
                config.write_text(json.dumps({'version': 1, 'services': {name: cfg}}), encoding='utf-8')
                with patch.dict(os.environ, {'HARNESS_RPC_TEST_KEY': 'fixture',
                                             'SYNLOVE_SERVICE_CONFIG': str(config), 'PYTHONUTF8': '1'}):
                    host = ServiceHost(name, ServiceCatalog(config))
                    thread = threading.Thread(target=host.serve, args=('127.0.0.1', 0), daemon=True)
                    thread.start()
                    try:
                        for _ in range(500):
                            if host.server and hasattr(host.server, 'service'):
                                break
                            time.sleep(.01)
                        base = 'http://127.0.0.1:%d/v1' % host.server.server_port
                        for mode in ('source', 'built'):
                            result = subprocess.run([shutil.which('node'), '--no-warnings',
                                                     str(root / 'tests/HarnessServiceRpcFixture.mjs'),
                                                     name, base, 'fixture', mode], cwd=root, capture_output=True,
                                                    text=True, encoding='utf-8', timeout=45)
                            self.assertEqual(result.returncode, 0, mode + ': ' + result.stdout + result.stderr)
                            self.assertEqual(json.loads(result.stdout), {'ok': True, 'service': name})
                            with patch.object(host.store, 'get', side_effect=OSError('fixture poll failure')):
                                failure = subprocess.run([shutil.which('node'), '--no-warnings',
                                                          str(root / 'tests/HarnessServiceRpcFixture.mjs'),
                                                          name + 'Failure', base, 'fixture', mode], cwd=root,
                                                         capture_output=True, text=True, encoding='utf-8', timeout=45)
                            self.assertEqual(failure.returncode, 0, failure.stdout + failure.stderr)
                            for _ in range(500):
                                if not host.slot.locked():
                                    break
                                time.sleep(.01)
                            self.assertFalse(host.slot.locked(), '失败轮询对应Worker仍未回收')
                            calls = []

                            def slow_call(adapter, message):
                                """adapter/message为本次隔离操作；延迟返回以验证整次HTTP超时，不执行真实业务。"""
                                calls.append(message)
                                time.sleep(1.5)
                                return {'result': {'structuredContent': {}}}

                            with patch('microServices.McpAdapter.McpAdapter.call', slow_call):
                                timeout = subprocess.run([shutil.which('node'), '--no-warnings',
                                                          str(root / 'tests/HarnessServiceRpcFixture.mjs'),
                                                          name + 'Timeout', base, 'fixture', mode], cwd=root,
                                                         capture_output=True, text=True, encoding='utf-8', timeout=15)
                                for _ in range(500):
                                    if not host.slot.locked():
                                        break
                                    time.sleep(.01)
                            self.assertEqual(timeout.returncode, 0, timeout.stdout + timeout.stderr)
                            self.assertEqual(len(calls), 1, '超时不能重提写操作')
                    finally:
                        host.server.shutdown()
                        thread.join(5)
