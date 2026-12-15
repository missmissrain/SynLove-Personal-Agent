"""功能：验证源码回退预检、原字节恢复及失败后的当前版本保护。
实现：独占临时四仓清单与真实文件；仅宿主执行使用假回调，真实宿主另由服务器隔离验收。
注册参数：无，不连接网络，不改生产或业务库。
"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.acceptance.SourceRollbackAcceptance import SourceRollbackAcceptance


class SourceRollbackAcceptanceTests(unittest.TestCase):
    """预检失败不修改源码，旧版运行失败也必须恢复当前全部差异。"""

    def setUp(self):
        """无参数；建立旧版本、当前版本、历史原字节和非源码业务文件。"""
        self.temp = tempfile.TemporaryDirectory(prefix='refactor-acceptance-fixture-')
        self.root = Path(self.temp.name)
        self.repo = self.root / 'personal-agent'
        self.repo.mkdir()
        self.history = self.root / 'History'
        self.history.mkdir()
        self.before = {'personal-agent/App.py': b'old\r\n', 'personal-agent/Retired.py': b'legacy\n'}
        self.after = {'personal-agent/App.py': b'new\n', 'personal-agent/New.py': b'added\n'}
        for name, body in self.before.items():
            path = self.history / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        for name, body in self.after.items():
            (self.root / name).write_bytes(body)
        (self.repo / 'business.sqlite').write_bytes(b'private-data')
        self.old = self._manifest('Before.json', self.before, ['personal-agent/New.py'])
        self.new = self._manifest('After.json', self.after, ['personal-agent/Retired.py'])

    def tearDown(self):
        """无参数；只清除本测试独占临时目录。"""
        self.temp.cleanup()

    def _manifest(self, name, files, deleted):
        """name为清单名，files为相对源码字节，deleted为应不存在的旧路径。"""
        path = self.root / name
        path.write_text(json.dumps({'files': [{'path': key, 'sha256': hashlib.sha256(data).hexdigest()}
                                             for key, data in files.items()], 'deleted': deleted}), encoding='utf-8')
        return path

    def _tool(self):
        """无参数；装配只允许本测试隔离根的正式回退器。"""
        return SourceRollbackAcceptance(self.root, self.old, self.new, [self.history])

    def _assert_version(self, files):
        """files为预期版本；检查差异文件存在性、原字节和业务文件未变化。"""
        for name in set(self.before) | set(self.after):
            path = self.root / name
            self.assertEqual(path.read_bytes() if path.exists() else None, files.get(name))
        self.assertEqual((self.repo / 'business.sqlite').read_bytes(), b'private-data')

    def test_roundtrip_restores_original_bytes_and_retired_paths(self):
        """旧源码和当前源码各运行一次；两阶段分别看到正确原字节与退役路径。"""
        tool = self._tool()
        seen = []

        def host(label):
            """label为被验版本；检查磁盘状态，不替代回退文件逻辑。"""
            self._assert_version(self.before if label == 'before' else self.after)
            seen.append(label)
            return {'ok': True}

        with patch.object(tool, '_run_host', side_effect=host):
            result = tool.run_acceptance()
        self.assertEqual(seen, ['before', 'after'])
        self.assertTrue(result['ok'])
        self.assertTrue(result['restoredCurrent'])
        self.assertEqual(result['changedFiles'], 3)
        self._assert_version(self.after)

    def test_old_host_failure_still_restores_current(self):
        """旧版启动失败时保留错误与失败证据，当前源码和无关业务文件仍完全恢复。"""
        tool = self._tool()
        with patch.object(tool, '_run_host', side_effect=[RuntimeError('old host failed'), {'ok': True}]) as host:
            with self.assertRaisesRegex(RuntimeError, 'old host failed'):
                tool.run_acceptance()
        self.assertEqual([call.args[0] for call in host.call_args_list], ['before', 'after'])
        self._assert_version(self.after)
        result = json.loads((tool.out / '源码版本回退验收.json').read_text(encoding='utf-8'))
        self.assertFalse(result['ok'])
        self.assertTrue(result['restoredCurrent'])
        self.assertTrue(result['after']['ok'])
        self.assertEqual(result['beforeError']['message'], 'old host failed')

    def test_missing_original_bytes_rejects_before_any_mutation(self):
        """历史字节缺失时只保存已能解析的快照，禁止开始替换任何当前源码。"""
        (self.history / 'personal-agent/Retired.py').unlink()
        tool = self._tool()
        with self.assertRaisesRegex(ValueError, '缺少原字节'):
            tool.run_acceptance()
        self._assert_version(self.after)

    def test_current_tampering_rejects_without_overwriting_edits(self):
        """当前字节偏离清单时保留现场修改，不能把未知改动覆盖成清单版本。"""
        target = self.repo / 'App.py'
        target.write_bytes(b'other-agent-edit')
        tool = self._tool()
        with self.assertRaisesRegex(ValueError, '完整源码摘要不符'):
            tool.run_acceptance()
        self.assertEqual(target.read_bytes(), b'other-agent-edit')

    def test_manifest_escape_and_production_root_are_rejected(self):
        """拒绝父级越界、绝对路径及非隔离根；不进行任何源码替换。"""
        for name in ('../outside.py', 'personal-agent/../../outside.py', str(self.repo / 'App.py')):
            value = {'files': [{'path': name, 'sha256': 'a' * 64}]}
            self.old.write_text(json.dumps(value), encoding='utf-8')
            with self.assertRaises(ValueError):
                self._tool()
        with self.assertRaisesRegex(ValueError, '只允许隔离验收根'):
            SourceRollbackAcceptance(self.repo, self.old, self.new, [])
        self._assert_version(self.after)
