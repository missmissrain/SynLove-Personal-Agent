"""功能：验证 OpenCode 版本适配已归 coding 插件。
实现：假进程管理器返回主版本，校验旧版 attach 与新版 server 参数转换。
注册参数：无；统一回归阶段由 unittest discover 执行。
"""
import unittest
import os
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pluginService.plugins.coding.CodexExecutor import CodexExecutor
from pluginService.plugins.coding.OpenCodeCommand import OpenCodeCommand


class OpenCodeCommandTests(unittest.TestCase):
    """版本查询和参数适配只由插件侧承担。"""

    def test_major_versions_keep_same_workspace_and_session(self):
        """无参数；1.x 保留旧协议，2.x 转为 server 且不传无效 --dir。"""
        command = ["opencode.exe", "run", "--auto", "--attach", "http://localhost:4096",
                   "--dir", "G:/project", "--fork", "-s", "session123", "hello"]
        manager = Mock()
        for version, expected in ((b"1.0.0", command),
                                  (b"2.0.0", ["opencode.exe", "run", "--auto", "--server",
                                               "http://localhost:4096", "--fork", "-s", "session123", "hello"]),
                                  (b"opencode v2.4.3\r\n", ["opencode.exe", "run", "--auto", "--server",
                                               "http://localhost:4096", "--fork", "-s", "session123", "hello"])):
            manager.run.return_value = SimpleNamespace(stdout=version, returncode=0)
            result = OpenCodeCommand(manager).adapt_args("opencode.exe", command, "http://localhost:4096", {})
            self.assertEqual(result, expected)

    def test_unknown_version_fails_before_task(self):
        """无参数；版本无法确认时不允许提交长任务或静默猜版本。"""
        manager = Mock()
        manager.run.return_value = SimpleNamespace(stdout=b"unknown", returncode=0)
        with self.assertRaisesRegex(RuntimeError, "版本"):
            OpenCodeCommand(manager).adapt_args("opencode.exe", ["opencode.exe", "run"], "", {})

    def test_opencode_password_is_scoped_to_its_engine(self):
        """无参数；只有 OpenCode 子进程取得专属密码，通用凭据继续过滤。"""
        with patch.dict(os.environ, {"OPENCODE_PASSWORD": "fixture-password",
                                    "PRIVATE_API_TOKEN": "fixture-token"}, clear=True):
            self.assertEqual(CodexExecutor._environment("opencode"), {"OPENCODE_PASSWORD": "fixture-password"})
            self.assertEqual(CodexExecutor._environment("codex"), {})
