"""功能：验证自迭代配置归主动服务与每日计划真实切换。
实现：临时JSON、真实Scheduler与HTTP，不执行技能、维护、模型或通知。
注册参数：无。
"""
import json
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from iteration.JobRegistry import JobRegistry
from iteration.Scheduler import Scheduler
from proactive.IterationSettings import IterationSettings
from proactive.ProactiveService import ProactiveService
from kernel.transport.HttpJson import JsonHttpClient
from kernel.process.ProcessManager import ProcessManager


class IterationSettingsTests(unittest.TestCase):
    """覆盖旧字段保留、所有权、错误回执和跨语言读写闭环。"""

    def setUp(self):
        """无参数；建立禁用每日任务，仅测试配置，禁止自动执行。"""
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / 'config/iteration.json'
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({'custom': 'preserve', 'jobs': [{
            'name': 'skills', 'enabled': False, 'command': ['unused'],
            'schedule': {'type': 'daily', 'at': '03:00'}, 'custom': 'keep'}]}), encoding='utf-8')
        self.scheduler = Scheduler(self.root, JobRegistry(self.path))
        self.addCleanup(self.scheduler.stop)
        self.settings = IterationSettings(self.root, self.scheduler)

    def test_controls_project_only_public_fields_and_live_schedule(self):
        """旧维护文件时间不作为真相，私有路径和仓库配置不能进入控件。"""
        self.settings.path.write_text(json.dumps({'skillHour': '01:00', 'repositories': ['private-path'],
            'execution': {'primaryInbox': 'secret-location'}}), encoding='utf-8')
        rows = self.settings.controls()
        values = {row['key']: row['value'] for row in rows}
        self.assertEqual(values['iteration.skillHour'], '03:00')
        self.assertNotIn('iteration.maintenanceHour', values)
        self.assertEqual(values['iteration.primaryDevice'], 'tianxuanLaptop')
        self.assertNotIn('private-path', json.dumps(rows))
        self.assertNotIn('secret-location', json.dumps(rows))

    def test_settings_preserve_private_fields_and_reject_invalid_values(self):
        """正常设置保留未开放字段；非法字段、类型或数值不能写文件。"""
        self.settings.path.write_text(json.dumps({'repositories': [1], 'execution': {'primaryInbox': 'keep'}}), encoding='utf-8')
        for key, value in [('skillEnabled', '0'), ('primaryDevice', 'server'), ('timeoutSec', '1800')]:
            self.assertTrue(self.settings.save(key, value)['ok'])
        data = json.loads(self.settings.path.read_text('utf-8'))
        self.assertEqual(data['repositories'], [1])
        self.assertFalse(data['skillEnabled'])
        self.assertEqual(data['execution'], {'primaryInbox': 'keep', 'primaryDevice': 'server', 'timeoutSec': 1800})
        before = self.settings.path.read_bytes()
        for key, value in [('repositories', 'x'), ('timeoutSec', '999999'), ('primaryDevice', 'unknown'), ('enabled', True)]:
            with self.assertRaises(ValueError):
                self.settings.save(key, value)
        self.assertEqual(before, self.settings.path.read_bytes())

    def test_daily_update_changes_actual_plan_and_persisted_registry(self):
        """修改时间真正写任务表并重算nextAt，不写旧时间字段或改任务启用/命令。"""
        before = self.path.read_bytes()
        self.settings.save('skillHour', '04:00')
        self.assertNotEqual(before, self.path.read_bytes())
        self.assertEqual(before, self.path.with_suffix('.json.bak').read_bytes())
        loaded = JobRegistry(self.path).get('skills')
        self.assertEqual(loaded['schedule'], {'type': 'daily', 'at': '04:00'})
        self.assertFalse(loaded['enabled'])
        self.assertEqual(loaded['command'], ['unused'])
        self.assertEqual(time.strftime('%H:%M', time.localtime(self.scheduler.state['skills']['nextAt'])), '04:00')
        raw = json.loads(self.path.read_text('utf-8'))
        self.assertEqual(raw['custom'], 'preserve')
        self.assertEqual(raw['jobs'][0]['custom'], 'keep')
        self.assertFalse(self.settings.path.exists())

    def test_unknown_running_and_external_edits_are_rejected(self):
        """不创建未登记任务，运行中或未知结果任务不改计划，也不覆盖外部改动。"""
        with self.assertRaises(KeyError):
            self.settings.save('maintenanceHour', '03:30')
        for flag in ['running', 'blocked']:
            self.scheduler.state['skills'] = {flag: True}
            with self.assertRaises(RuntimeError):
                self.settings.save('skillHour', '04:00')
        self.scheduler.state.clear()
        self.path.write_text(self.path.read_text('utf-8') + '\n', encoding='utf-8')
        with self.assertRaisesRegex(RuntimeError, '服务外修改'):
            self.settings.save('skillHour', '04:00')

    def test_write_failure_is_not_acknowledged(self):
        """原子替换失败时不返回成功、不更新内存任务计划或覆盖原配置。"""
        old = self.path.read_bytes()
        with patch.object(Path, 'replace', side_effect=PermissionError('fixture')):
            with self.assertRaises(PermissionError):
                self.settings.save('skillHour', '04:00')
        self.assertEqual(self.path.read_bytes(), old)
        self.assertEqual(self.scheduler.registry.get('skills')['schedule']['at'], '03:00')

    def test_old_completion_snapshot_cannot_restore_previous_time(self):
        """完成回调持有旧任务副本时，重排仍使用当前登记计划，不能覆盖新设置。"""
        old = dict(self.scheduler.registry.get('skills'))
        self.settings.save('skillHour', '04:00')
        self.scheduler._plan_after(old, 0)
        at = self.scheduler.state['skills']['nextAt']
        self.assertEqual(time.strftime('%H:%M', time.localtime(at)), '04:00')

    def test_nonpreset_existing_time_is_visible_and_valid(self):
        """03:40等现有真实时间必须显示，不能被GUI预设选项替换为默认值。"""
        self.scheduler.set_daily('skills', '03:40')
        row = next(row for row in self.settings.controls() if row['key'] == 'iteration.skillHour')
        self.assertEqual(row['value'], '03:40')
        self.assertIn({'label': '03:40', 'value': '03:40'}, row['options'])
        self.assertTrue(self.settings.save('skillHour', '03:40')['ok'])
        with self.assertRaises(ValueError):
            self.settings.save('skillHour', '24:00')

    def test_real_http_and_node_gui_adapter(self):
        """Node适配器经真实Python服务读写，验证错误状态且不启动任何业务子进程。"""
        service = ProactiveService(self.root, '127.0.0.1', 0, iteration=self.scheduler,
            plugins=Mock(run_once=Mock(return_value={})), presence=Mock(), activation=Mock())
        thread = threading.Thread(target=service.serve_forever, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while service.server is None and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertIsNotNone(service.server)
            base = 'http://127.0.0.1:%d' % service.server.server_port
            client = JsonHttpClient(base)
            for body, code in [([], 400), ({'key': 'timeoutSec', 'value': '1'}, 400),
                               ({'key': 'maintenanceHour', 'value': '03:30'}, 404)]:
                status, _ = client.request_response('POST', '/v1/settings', json.dumps(body).encode(), accept_errors=True)
                self.assertEqual(status, code)
            self.scheduler.state['skills'] = {'blocked': True}
            status, _ = client.request_response('POST', '/v1/settings', b'{"key":"skillHour","value":"04:00"}', accept_errors=True)
            self.assertEqual(status, 409)
            self.scheduler.state.clear()
            source = Path(__file__).resolve().parents[1] / 'console/SelfIterationStore.mjs'
            script = 'import { SelfIterationStore } from %s;' % json.dumps(source.as_uri())
            script += ('const store=new SelfIterationStore(()=>({cfg:{baseURL:process.argv[1]},key:""}));'
                       'await store.save_setting("skillEnabled","0");await store.save_setting("skillHour","04:00");'
                       'console.log(JSON.stringify(await store.list_controls()))')
            result = ProcessManager(self.root).run(['node', '--input-type=module', '-e', script, base + '/v1'], timeout=10, check=True)
            values = {row['key']: row['value'] for row in json.loads(result.stdout.decode('utf-8'))}
            self.assertFalse(values['iteration.skillEnabled'])
            self.assertEqual(values['iteration.skillHour'], '04:00')
            self.assertEqual(JobRegistry(self.path).get('skills')['schedule']['at'], '04:00')
            self.assertNotIn('exitCode', self.scheduler.state['skills'])
            service.settings.path.write_text('{', encoding='utf-8')
            status, _ = client.request_response('GET', '/v1/settings', accept_errors=True)
            self.assertEqual(status, 500)
        finally:
            service.stop()
            thread.join(5)
