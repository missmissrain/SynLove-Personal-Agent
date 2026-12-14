"""功能：验证控制台经公共JS传输读取真实Python主动宿主。
实现：临时任务登记、随机HTTP端口和Node子进程，不启动模型、设备或通知。
注册参数：无；依赖本机Node与Python。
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
from kernel.process.ProcessManager import ProcessManager
from proactive.ProactiveService import ProactiveService


class ProactiveDashboardTests(unittest.TestCase):
    """验证跨语言真实协议，不用Windows任务或本机状态副本。"""

    def test_node_dashboard_reads_real_proactive_host(self):
        """随机端口部署隔离宿主，Node页面仓储只读禁用任务和计划。"""
        with TemporaryDirectory() as folder, patch.dict('os.environ', {'DSH_PROACTIVE_ENABLED': '0'}):
            root = Path(folder)
            config = root / 'config/iteration.json'
            config.parent.mkdir()
            config.write_text(json.dumps({'jobs': [{'name': 'fixture', 'command': ['unused'],
                'enabled': False, 'schedule': {'type': 'daily', 'at': '03:30'}}]}), encoding='utf-8')
            scheduler = Scheduler(root, JobRegistry(config))
            service = ProactiveService(root, '127.0.0.1', 0, plugins=Mock(run_once=Mock(return_value={})), iteration=scheduler,
                                       presence=Mock(), activation=Mock())
            thread = threading.Thread(target=service.serve_forever, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while service.server is None and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(service.server)
                source = Path(__file__).resolve().parents[1] / 'console/dashboard/DashboardStore.mjs'
                script = 'import { DashboardStore } from %s;\n' % json.dumps(source.as_uri())
                script += ('const store=new DashboardStore({project:process.argv[1],env:{'
                           'SYNLOVE_PROACTIVE_BASE_URL:process.argv[2]}});'
                           'console.log(JSON.stringify(await store.proactive_tasks()))')
                result = ProcessManager(root).run(['node', '--input-type=module', '-e', script, str(root),
                    'http://127.0.0.1:%d/v1' % service.server.server_port], timeout=10, check=True)
                payload = json.loads(result.stdout.decode('utf-8'))
                rows = payload['rows']
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['status'], 'Disabled')
                self.assertEqual(rows[0]['rule'], '每天 03:30')
                self.assertEqual(rows[0]['id'], 'proactive-fixture')
                self.assertIsNone(rows[0]['nextAt'])
                self.assertEqual(scheduler.state, {})
            finally:
                service.stop()
                thread.join(5)
