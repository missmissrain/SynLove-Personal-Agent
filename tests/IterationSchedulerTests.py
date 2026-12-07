"""功能：验证主动调度使用公共进程层时的状态、超时和重试。

实现：临时配置与真实轻量 Python 子进程，不执行任何业务任务或通知。
注册参数：无，临时目录测试后清理。
"""

import os
import json
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from iteration.Scheduler import Scheduler


class IterationSchedulerTests(unittest.TestCase):
    """验证任务状态及公共执行器的生命周期。"""

    def setUp(self):
        """无参数；注册一个临时手动任务，并继承 UTF-8 子进程环境。"""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {'PYTHONUTF8': '1'})
        env.start()
        self.addCleanup(env.stop)
        self.job = {'name': 'fixture', 'description': '测试', 'enabled': True,
                    'schedule': {'type': 'manual'}, 'command': [sys.executable, '-c', "print('done')"],
                    'timeout': 3, 'retries': 0}
        registry = Mock()
        registry.get.return_value = self.job
        registry.list.return_value = [self.job]
        self.scheduler = Scheduler(temp.name, registry)
        self.addCleanup(self.scheduler.process.stop_all)

    def test_success_logs_output_and_completes(self):
        """无参数；真实子进程成功后记录完成状态、stdout 和手动计划。"""
        state = self.scheduler.run('fixture')
        self.assertFalse(state['running'])
        self.assertEqual(state['exitCode'], 0)
        self.assertEqual(state['error'], '')
        self.assertEqual(state['nextAt'], 0)
        self.assertIn('done', (self.scheduler.logs / 'fixture.log').read_text())

    def test_failure_records_stderr_and_schedules_retry(self):
        """无参数；失败退出保留 stderr，并按原重试间隔安排下一次。"""
        self.job.update(command=[sys.executable, '-c', "import sys; print('failed',file=sys.stderr); sys.exit(4)"],
                        retries=1, retryMinutes=2)
        before = time.time()
        state = self.scheduler.run('fixture')
        self.assertEqual(state['exitCode'], 4)
        self.assertEqual(state['attempts'], 1)
        self.assertGreaterEqual(state['nextAt'], before + 120)
        self.assertIn('failed', (self.scheduler.logs / 'fixture.log').read_text())

    def test_timeout_stops_only_its_child(self):
        """无参数；超时任务被公共管理器回收并写入 timeout 错误。"""
        self.job.update(command=[sys.executable, '-c', 'import time;time.sleep(10)'], timeout=.15)
        state = self.scheduler.run('fixture')
        self.assertEqual((state['exitCode'], state['error']), (-1, 'timeout'))
        self.assertFalse(state['running'])
        self.assertFalse(self.scheduler.process.status('fixture')['running'])

    def test_spawn_failure_is_recorded(self):
        """无参数；不存在的命令显式落盘，任务不会永久标记 running。"""
        self.job['command'] = ['not-a-real-synlove-command']
        state = self.scheduler.run('fixture')
        self.assertEqual(state['exitCode'], -1)
        self.assertEqual(state['error'], 'FileNotFoundError')
        self.assertFalse(state['running'])

    def test_duplicate_running_task_is_rejected(self):
        """无参数；已有运行标记时拒绝同名任务，不产生第二个子进程。"""
        self.scheduler.state['fixture'] = {'running': True}
        with self.assertRaisesRegex(RuntimeError, '正在执行'), patch.object(self.scheduler.process, 'spawn') as spawn:
            self.scheduler.run('fixture')
        spawn.assert_not_called()

    def test_stop_reaps_owned_process_tree_and_rejects_new_work(self):
        """统一宿主停止时回收真实长任务，等待线程结束且禁止新的执行。"""
        self.job.update(command=[sys.executable, '-c', 'import time;time.sleep(30)'], timeout=40)
        self.scheduler.run('fixture', wait=False)
        deadline = time.monotonic() + 5
        while not self.scheduler.process.status('fixture')['running'] and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(self.scheduler.process.status('fixture')['running'])
        with patch.object(self.scheduler.process, 'stop', wraps=self.scheduler.process.stop) as stop:
            self.scheduler.stop()
        stop.assert_called_once_with('fixture', tree=True)
        self.assertFalse(self.scheduler.workers['fixture'].is_alive())
        self.assertFalse(self.scheduler.process.status('fixture')['running'])
        state = self.scheduler.status()['jobs'][0]
        self.assertFalse(state['running'])
        self.assertTrue(state['blocked'])
        self.assertEqual(state['error'], 'stopped_unknown_result')
        with self.assertRaisesRegex(RuntimeError, '正在停止'):
            self.scheduler.run('fixture')

    def test_restart_blocks_unknown_result_without_replaying(self):
        """崩溃遗留running不永久卡住或自动重放，只有显式run可重试。"""
        self.scheduler.state_path.write_text(json.dumps({
            'fixture': {'running': True, 'startedAt': time.time() - 100, 'nextAt': 1}
        }), encoding='utf-8')
        recovered = Scheduler(self.scheduler.root, self.scheduler.registry)
        self.assertTrue(json.loads(recovered.state_path.read_text(encoding='utf-8'))['fixture']['running'])
        recovered.recover_interrupted()
        with patch.object(recovered.process, 'spawn') as spawn:
            recovered._tick(time.time())
        spawn.assert_not_called()
        state = recovered.status()['jobs'][0]
        self.assertFalse(state['running'])
        self.assertTrue(state['blocked'])
        self.assertEqual(state['error'], 'interrupted_unknown_result')
        state = recovered.run('fixture')
        self.assertEqual(state['exitCode'], 0)
        self.assertFalse(state['blocked'])
