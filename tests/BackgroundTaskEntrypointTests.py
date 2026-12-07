"""功能：验证旧计划任务入口只向主动服务提交已登记任务。
实现：临时日志和服务替身，不执行维护、技能评审、模型或真实通知。
注册参数：无。
"""
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from tools.RunBackgroundTask import main


class BackgroundTaskEntrypointTests(unittest.TestCase):
    """接收成功与业务完成分开，服务失败不回退本地执行。"""

    def test_known_task_submits_once_and_records_acceptance(self):
        """两类旧入口使用相同任务名提交一次，日志只声明服务已接收。"""
        with TemporaryDirectory() as root:
            for name in ("skills", "maintenance"):
                client = Mock()
                client.run_job.return_value = {"running": True}
                self.assertEqual(main(["--task", name], root=root, client=client), 0)
                client.run_job.assert_called_once_with(name)
                value = json.loads((Path(root) / "runtime" / (name + "-scheduled.log")).read_text(encoding="utf-8"))
                self.assertTrue(value["accepted"])
                self.assertEqual(value["value"], {"running": True})

    def test_service_failure_returns_error_without_local_fallback(self):
        """服务拒绝或未登记任务时返回非零；不直接启动原业务脚本。"""
        with TemporaryDirectory() as root:
            client = Mock()
            client.run_job.side_effect = RuntimeError("服务返回HTTP 404")
            self.assertEqual(main(["--task", "skills"], root=root, client=client), 1)
            client.run_job.assert_called_once_with("skills")
            value = json.loads((Path(root) / "runtime/skills-scheduled.log").read_text(encoding="utf-8"))
            self.assertFalse(value["ok"])
            self.assertIn("404", value["error"])

    def test_real_http_submission_runs_registered_child_only(self):
        """旧入口经真实HTTP和Scheduler执行隔离子进程，业务脚本不在入口内执行。"""
        from iteration.JobRegistry import JobRegistry
        from iteration.Scheduler import Scheduler
        from proactive.ProactiveService import ProactiveService
        from proactive.ProactiveClient import ProactiveClient
        with TemporaryDirectory() as root:
            root = Path(root)
            marker = root / 'fixture.txt'
            config = root / 'config/iteration.json'
            config.parent.mkdir()
            config.write_text(json.dumps({'jobs': [{
                'name': 'skills', 'command': [sys.executable, '-X', 'utf8', '-c',
                    'from pathlib import Path;Path(%r).write_text("fixture")' % str(marker)],
                'schedule': {'type': 'manual'}, 'timeout': 5,
            }]}), encoding='utf-8')
            scheduler = Scheduler(root, JobRegistry(config))
            reminder = Mock()
            reminder.run_once.return_value = 0
            service = ProactiveService(root, '127.0.0.1', 0, plugins=reminder, iteration=scheduler,
                                       presence=Mock(), activation=Mock())
            thread = threading.Thread(target=service.serve_forever, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while service.server is None and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(service.server)
                client = ProactiveClient(config={
                    'baseURL': 'http://127.0.0.1:%d/v1' % service.server.server_port,
                    'timeoutSeconds': 3, 'management': 'external'})
                self.assertEqual(main(['--task', 'skills'], root=root, client=client), 0)
                while scheduler.state['skills']['running'] and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertEqual(scheduler.state['skills']['exitCode'], 0)
                self.assertEqual(marker.read_text(), 'fixture')
            finally:
                service.stop()
                thread.join(5)
