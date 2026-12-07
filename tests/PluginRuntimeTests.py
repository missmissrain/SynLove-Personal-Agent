"""功能：验证插件端点装配、外部调度与JSON控制回执；仅临时配置和真实回环HTTP。
注册参数：无，不发送真实通知、不调用模型或设备。
"""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import JsonHttpClient
from pluginService.service.PluginRuntime import PluginRuntime


class PluginRuntimeTests(unittest.TestCase):
    """同一公共宿主保留数据绑定、就绪状态与外部调度语义。"""

    def test_roles_and_incomplete_import_fail_before_state_creation(self):
        """无参数；插件端点不能冒充Core，导入未完成也不能创建第二套运行状态。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'data'
            with self.assertRaisesRegex(ValueError, '未知插件'):
                PluginRuntime.create_host('core', Mock(), root)
            self.assertFalse(root.exists())
            (root / 'runtime').mkdir(parents=True)
            (root / 'runtime/migrationInProgress.json').write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError, '导入未完成'):
                PluginRuntime.create_host('reminders', Mock(), root)
            self.assertFalse((root / 'runtime/microServices').exists())

    def test_failed_schedule_submission_keeps_same_day_retryable(self):
        """无参数；真实日程库的当日领取在提交失败后可重试，仅确认入队后消费一次。"""
        from pluginService.plugins.news.NewsSchedule import NewsSchedule
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / 'services.json'
            config.write_text(json.dumps({'version': 1, 'services': {'digest': {
                'baseURL': 'http://127.0.0.1:1/v1', 'management': 'external', 'background': False}}}), encoding='utf-8')
            host = PluginRuntime.create_host('digest', ServiceCatalog(config), root)
            try:
                store = NewsSchedule(root, host.state / 'schedule.sqlite')
                store.configure({'action': 'set', 'time': '00:00'}, None)
                with patch.object(host, 'submit', side_effect=RuntimeError('fixture reject')):
                    self.assertFalse(host.schedule_tick()['ok'])
                key = store.claim_due()
                self.assertIsNotNone(key)
                with patch.object(host, 'submit', return_value={'state': 'running'}):
                    value = host.schedule_tick()
                self.assertTrue(value['ok'])
                self.assertEqual(value['key'], key)
                self.assertIsNone(store.claim_due())
            finally:
                host.close()

    def test_external_schedule_health_and_json_control_responses(self):
        """无参数；外部调度不开内部线程，大小JSON控制请求保留状态，探针失效如实返回。"""
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'SYNLOVE_RUNTIME_TEST_KEY': 'fixture'}):
            root = Path(folder)
            config = root / 'services.json'
            config.write_text(json.dumps({'version': 1, 'services': {'reminders': {
                'baseURL': 'http://127.0.0.1:1/v1', 'management': 'external', 'scheduler': 'external',
                'apiKeyEnv': 'SYNLOVE_RUNTIME_TEST_KEY', 'background': True}}}), encoding='utf-8')
            host = PluginRuntime.create_host('reminders', ServiceCatalog(config), root)
            thread = threading.Thread(target=host.serve, args=('127.0.0.1', 0), daemon=True)
            with patch.object(host, 'submit', return_value={'state': 'running'}) as submit:
                thread.start()
                try:
                    for _ in range(500):
                        if host.server:
                            break
                        time.sleep(.01)
                    self.assertIsNotNone(host.server)
                    client = JsonHttpClient('http://127.0.0.1:%d/v1' % host.server.server_port, token='fixture')
                    for count in (1, 10000):
                        for _ in range(8):
                            self.assertTrue(client.request_json('POST', '/schedule/tick', {'padding': '欣' * count})['ok'])
                    self.assertEqual(submit.call_count, 16)
                    self.assertTrue(all(call.kwargs['internal'] for call in submit.call_args_list))
                    with patch.object(host.readiness, 'check_ready', return_value=False):
                        value = client.request_json('GET', '/health')
                        self.assertFalse(value['ok'])
                        self.assertEqual(value['service'], 'reminders')
                    self.assertTrue(client.request_json('GET', '/health')['ok'])
                    self.assertTrue(client.request_json('POST', '/shutdown', {'padding': '欣' * 10000})['ok'])
                finally:
                    if host.server:
                        host.server.shutdown()
                        host.server.server_close()
                    thread.join(10)
                    host.close()
