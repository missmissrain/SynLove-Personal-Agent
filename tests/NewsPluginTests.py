"""功能：新闻插件统一入口契约测试。
实现：使用临时根目录和假进程执行器，验证插件发现、能力和错误边界。
注册参数：无；不采集网络、不调用模型、不发送消息。
"""

import tempfile
import unittest
from pathlib import Path

from pluginService.plugins.news.Plugin import Plugin


class FakeResult:
    """假进程结果。"""

    returncode = 0
    stdout = b"dry-run ok"
    stderr = b""


class FakeExecutor:
    """记录命令并返回固定成功结果。"""

    def __init__(self):
        """无参数；创建调用记录。"""
        self.commands = []

    def run(self, command, cwd=None, timeout=None):
        """记录命令与超时，不创建外部进程。"""
        self.commands.append((command, cwd, timeout))
        return FakeResult()


class NewsPluginTests(unittest.TestCase):
    """验证新闻插件通过统一入口执行。"""

    def test_capabilities_and_run(self):
        """无参数；返回新闻能力并把运行请求交给共享进程入口。"""
        with tempfile.TemporaryDirectory() as temp:
            executor = FakeExecutor()
            plugin = Plugin(Path(temp), executor)
            self.assertEqual(plugin.capabilities(), ["news"])
            result = plugin.handle("run", {"dry_run": True, "limit": 2})
            self.assertIn("dry-run ok", result["content"][0]["text"])
            self.assertEqual(executor.commands[0][2], 900)
            self.assertIn("--dry-run", executor.commands[0][0])

    def test_unknown_action_fails_explicitly(self):
        """action为未知值；明确抛出业务错误。"""
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "未知新闻动作"):
                Plugin(temp, FakeExecutor()).handle("unknown", {})


if __name__ == "__main__":
    unittest.main()
