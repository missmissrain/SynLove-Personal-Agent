"""功能：新闻插件统一入口契约测试。
实现：使用临时根目录和假进程执行器，验证插件发现、能力和错误边界。
注册参数：无；不采集网络、不调用模型、不发送消息。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from microServices.McpWorker import McpWorker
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
            self.assertIn("pluginService.plugins.news.RunDigest", executor.commands[0][0])

    def test_digest_alias_and_shared_mcp_use_same_schedule(self):
        """无参数；旧名写入日程和关注配置，新名读同一份数据，错误请求不覆盖。"""
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "news.json"
            path.write_text('{"untouched":true}', encoding="utf-8")
            env = {"SYNLOVE_SERVICE_DATA_DIR": temp, "SYNLOVE_DIGEST_CONFIG": str(path)}
            with patch.dict(os.environ, env):
                legacy, current = McpWorker("digest"), McpWorker("news")
                request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
                names = {tool["name"] for tool in legacy.handle(request)["result"]["tools"]}
                self.assertEqual(names, {"digest_run", "digest_schedule"})
                request["method"] = "tools/call"
                request["params"] = {"name": "digest_schedule", "arguments": {
                    "action": "set", "time": "09:15", "interest": "测试关注方向"}}
                result = legacy.handle(request)["result"]
                self.assertFalse(result.get("isError", False), result)
                request["params"] = {"name": "news_schedule", "arguments": {"action": "get"}}
                result = json.loads(current.handle(request)["result"]["content"][0]["text"])
                self.assertEqual((result["time"], result["enabled"]), ("09:15", True))
                request["params"]["arguments"] = {"action": "set", "maxItems": 9}
                self.assertIn("error", current.handle(request))
                self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                                 {"untouched": True, "interest": "测试关注方向"})

    def test_unknown_action_fails_explicitly(self):
        """action为未知值；明确抛出业务错误。"""
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "未知新闻动作"):
                Plugin(temp, FakeExecutor()).handle("unknown", {})


if __name__ == "__main__":
    unittest.main()
