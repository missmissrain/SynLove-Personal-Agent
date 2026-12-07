"""功能：真实 Git 回归迭代分支的隔离提交、重试和失败清理。

实现：临时仓库生成补丁，实际调用 worktree，验证原分支与用户文件保持完整。
注册参数：无，不访问远端仓库。
"""

import tempfile
import unittest
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager
from maintenance.IterationBranch import IterationBranch


class IterationBranchTests(unittest.TestCase):
    """验证公共进程出口执行的 Git 工作树事务。"""

    def setUp(self):
        """无参数；创建临时主仓库、原始提交与可应用补丁。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.process = ProcessManager(self.repo)
        self.git('init', '-q', '-b', 'main')
        self.file = self.repo / 'Model.py'
        self.file.write_text('value = 1\n', encoding='utf-8')
        self.git('add', 'Model.py')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@localhost',
                 'commit', '-qm', 'baseline')
        self.head = self.git('rev-parse', 'HEAD').stdout
        self.file.write_text('value = 2\n', encoding='utf-8')
        self.patch = self.root / 'change.patch'
        self.patch.write_bytes(self.git('diff').stdout)
        self.git('checkout', '--', 'Model.py')

    def git(self, *args):
        """args 为 Git 参数；执行本临时仓库命令并检查返回码。"""
        return self.process.run(['git', *args], timeout=15, check=True)

    def test_branch_commit_preserves_original_and_user_edit(self):
        """无参数；分支包含补丁，原 HEAD、分支及用户未提交文件完整保留。"""
        self.file.write_text('value = 9\n', encoding='utf-8')
        branch = IterationBranch(self.repo, 'fixture', self.patch, ['Model.py'])
        result = branch.create()
        self.assertTrue(branch.status()['exists'])
        self.assertNotEqual(result['commit'].encode(), self.head.strip())
        self.assertEqual(self.git('show', 'auto/iter/fixture:Model.py').stdout.strip(), b'value = 2')
        self.assertEqual(self.git('rev-parse', 'HEAD').stdout, self.head)
        self.assertEqual(self.git('branch', '--show-current').stdout.strip(), b'main')
        self.assertEqual(self.file.read_text().strip(), 'value = 9')
        self.assertEqual(self.git('worktree', 'list', '--porcelain').stdout.count(b'worktree '), 1)

    def test_same_round_can_be_recreated(self):
        """无参数；同一轮次重跑可替换已生成分支，原工作树始终可用。"""
        branch = IterationBranch(self.repo, 'fixture', self.patch, ['Model.py'])
        branch.create()
        self.assertEqual(branch.create()['branch'], 'auto/iter/fixture')
        self.assertEqual(self.git('rev-parse', 'HEAD').stdout, self.head)
        self.assertEqual(self.git('worktree', 'list', '--porcelain').stdout.count(b'worktree '), 1)

    def test_invalid_patch_fails_and_removes_worktree(self):
        """无参数；无效补丁显式失败且回收临时 worktree，原源码及 HEAD 完整。"""
        self.patch.write_text('invalid patch', encoding='utf-8')
        with self.assertRaises(Exception):
            IterationBranch(self.repo, 'bad', self.patch, ['Model.py']).create()
        self.assertEqual(self.git('rev-parse', 'HEAD').stdout, self.head)
        self.assertEqual(self.file.read_text().strip(), 'value = 1')
        self.assertEqual(self.git('worktree', 'list', '--porcelain').stdout.count(b'worktree '), 1)
