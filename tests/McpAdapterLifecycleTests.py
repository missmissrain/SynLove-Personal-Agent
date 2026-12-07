"""功能：验证MCP真实受管进程树在超时与并发取消时回收，不执行业务模型。
实现：临时Worker源码与PID标记，实际父子进程；参数无。
"""

import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

import KernelTests
from microServices.McpAdapter import McpAdapter


class McpAdapterLifecycleTests(unittest.TestCase):
    """通过真实派生子进程校验取消与超时生命周期。"""

    def setUp(self):
        """无参数；复制测试Worker到临时代码根，所有进程与文件仅归测试拥有。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        folder = self.root / 'microServices'
        folder.mkdir()
        shutil.copyfile(Path(__file__).parent / 'fixtures/TreeWorker.py', folder / 'McpWorker.py')
        self.marker = self.root / 'ChildPid.txt'
        self.adapter = McpAdapter(self.root, 'fixture', 1.5)

    def tearDown(self):
        """无参数；回收适配器和测试目录，避免测试遗留运行进程。"""
        self.adapter.close()
        self.temp.cleanup()

    def _assert_stopped(self):
        """无参数；检查父进程、真实子进程以及标准输入输出句柄已关闭。"""
        self.assertTrue(self.marker.is_file(), 'Worker没有真正派生测试子进程')
        pid = int(self.marker.read_text(encoding='utf-8'))
        deadline = time.monotonic() + 5
        while KernelTests.ProcessManagerTests._running(pid) and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertFalse(KernelTests.ProcessManagerTests._running(pid), 'Worker子进程仍运行')
        self.assertIsNotNone(self.adapter.child.poll())
        self.assertTrue(self.adapter.child.stdin.closed)
        self.assertTrue(self.adapter.child.stdout.closed)

    def test_timeout_reclaims_worker_and_child(self):
        """无参数；超时抛错且结束真实Worker父子进程与管道，不留后台工作。"""
        with self.assertRaises(TimeoutError):
            self.adapter.call({'marker': str(self.marker)})
        self._assert_stopped()

    def test_concurrent_cancel_reclaims_worker_and_child(self):
        """无参数；另一线程取消当前Worker时不死锁，父子进程与管道全部回收。"""
        self.adapter.timeout = 10
        errors = []

        def run():
            """无参数；在后台测试线程执行并保存预期取消异常。"""
            try:
                self.adapter.call({'marker': str(self.marker)})
            except Exception as error:
                errors.append(error)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not self.marker.exists() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(self.marker.exists())
            self.adapter.close()
        finally:
            self.adapter.close()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], RuntimeError)
        self._assert_stopped()
