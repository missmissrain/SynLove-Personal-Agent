"""功能：验证内部自修入口与CodexExecutor共用进程/命令实现；不启动真实CLI。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from pluginService.plugins.coding.CodexExecutor import CodexExecutor


class CodexExecutorRepairTests(unittest.TestCase):
    """维护、自修和插件编码都必须经过同一个执行器。"""

    def test_repair_uses_configured_native_binary_and_filters_secrets(self):
        """prompt/cwd/timeout传给公共ProcessManager，环境不含密钥变量。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'config').mkdir()
            (root / 'config/executionConfig.json').write_text(
                '{"binaries":{"codex":"C:/bin/codex.exe"}}', encoding='utf-8')
            manager = Mock()
            manager.run.return_value = Mock(returncode=0, stdout=b'fixed', stderr=b'')
            with patch.dict('os.environ', {'FIXTURE_TOKEN': 'secret', 'PATH': ''}, clear=False):
                ok, text = CodexExecutor(root, manager=manager).execute_repair('codex', '修复', root / 'src', 17)
            self.assertTrue(ok)
            self.assertEqual(text, 'fixed')
            command, kwargs = manager.run.call_args
            self.assertEqual(command[0][0], 'C:/bin/codex.exe')
            self.assertEqual(kwargs['cwd'], str(root / 'src'))
            self.assertEqual(kwargs['timeout'], 17)
            self.assertNotIn('FIXTURE_TOKEN', kwargs['env'])
