"""功能：验证重启工具迁入公共进程层后的等待和日志行为。

实现：临时目录运行轻量 Python 启动器，验证超时继续存活、标准错误日志和退出码。
注册参数：无，测试只启动自有临时脚本，结束后回收进程。
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kernel.process.ProcessManager import ProcessManager
from tools import RestartStack


class RestartStackLifecycleTests(unittest.TestCase):
    """真实临时子进程回归重启入口。"""

    def run_launcher(self, script, timeout, ready):
        """script 为临时启动器源码，timeout 为等待时长，ready 为模拟端口状态；返回结果、存活状态和日志。"""
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'PYTHONUTF8': '1'}):
            root = Path(tmp)
            (root / 'start_stack.py').write_text(script, encoding='utf-8')
            manager = ProcessManager(root)
            log_path = root / 'runtime' / 'restart.log'
            with patch.multiple(RestartStack, ROOT=root, RUNTIME=log_path.parent,
                                LOG_PATH=log_path, PROCESS_MANAGER=manager), \
                    patch.object(RestartStack, 'ports_ready', return_value=ready):
                try:
                    result = RestartStack.start_stack(sys.executable, timeout)
                    running = manager.status('restart-stack')['running']
                    log = log_path.read_text(encoding='utf-8')
                finally:
                    manager.stop_all()
            return result, running, log

    def test_timeout_keeps_launcher_and_live_stderr(self):
        """无参数；超时保留进程，由端口判就绪，并已实时保存 stderr。"""
        result, running, log = self.run_launcher(
            "import sys,time\nprint('ready',file=sys.stderr,flush=True)\ntime.sleep(10)\n", .5, True)
        self.assertTrue(result)
        self.assertTrue(running)
        self.assertIn('ready', log)
        self.assertIn('等待超时', log)

    def test_failed_exit_keeps_diagnostic(self):
        """无参数；启动失败时保存 stderr 并向调用方返回失败。"""
        result, running, log = self.run_launcher(
            "import sys\nprint('failed-start',file=sys.stderr,flush=True)\nsys.exit(2)\n", 3, False)
        self.assertFalse(result)
        self.assertFalse(running)
        self.assertIn('failed-start', log)

    def test_successful_exit_returns_success(self):
        """无参数；启动器成功退出时保持成功协议，日志包含 stdout。"""
        result, running, log = self.run_launcher("print('started',flush=True)\n", 3, False)
        self.assertTrue(result)
        self.assertFalse(running)
        self.assertIn('started', log)
