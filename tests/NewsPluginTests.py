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

from pluginService.service.PluginServiceApp import PluginServiceApp
from pluginService.service.mcp.PluginMcp import PluginMcp
from pluginService.plugins.news.NewsSchedule import NewsSchedule
from pluginService.plugins.news.Plugin import Plugin
from pluginService.plugins.news.store.NewsStore import NewsStore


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

    def run(self, command, cwd=None, env=None, timeout=None):
        """记录命令、数据根环境与超时，不创建外部进程。"""
        self.commands.append((command, cwd, timeout))
        assert env["SYNLOVE_NEWS_DATA_ROOT"] == str(cwd)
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

    def test_shared_mcp_uses_one_news_schedule(self):
        """无参数；公共 MCP 写入日程和关注配置，同一工具读回，错误请求不覆盖。"""
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "news.json"
            path.write_text('{"untouched":true}', encoding="utf-8")
            env = {"SYNLOVE_SERVICE_DATA_DIR": temp, "SYNLOVE_DIGEST_CONFIG": str(path)}
            with patch.dict(os.environ, env):
                current = PluginMcp(PluginServiceApp(Path(__file__).resolve().parents[1] / 'pluginService'))
                request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
                names = {tool["name"] for tool in current.handle(request, allowed_plugin='news')["result"]["tools"]}
                self.assertEqual(names, {"news_run", "news_schedule"})
                request["method"] = "tools/call"
                request["params"] = {"name": "news_schedule", "arguments": {
                    "action": "set", "time": "09:15", "interest": "测试关注方向"}}
                result = current.handle(request, allowed_plugin='news')["result"]
                self.assertFalse(result.get("isError", False), result)
                request["params"] = {"name": "news_schedule", "arguments": {"action": "get"}}
                result = json.loads(current.handle(request, allowed_plugin='news')["result"]["content"][0]["text"])
                self.assertEqual((result["time"], result["enabled"]), ("09:15", True))
                request["params"]["arguments"] = {"action": "set", "maxItems": 9}
                self.assertIn("error", current.handle(request, allowed_plugin='news'))
                self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                                 {"untouched": True, "interest": "测试关注方向"})

    def test_unknown_action_fails_explicitly(self):
        """action为未知值；明确抛出业务错误。"""
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "未知新闻动作"):
                Plugin(temp, FakeExecutor()).handle("unknown", {})

    def test_worker_snapshot_reads_metadata_without_creating_missing_databases(self):
        """无参数；统一插件快照在缺库时不建库，有库时只返回有限元数据。"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(__file__).resolve().parents[1]
            folder = Path(temp) / "新闻 #归档"
            path = folder / "新闻 #历史.db"
            environment = {"SYNLOVE_SERVICE_DATA_DIR": str(folder), "SYNLOVE_DIGEST_DB": str(path)}

            def snapshot():
                """无参数；从唯一新闻插件读取同一业务根的只读快照。"""
                with patch.dict(os.environ, environment):
                    return Plugin(root).handle("snapshot", {})

            self.assertEqual(snapshot(), {"events": [], "schedule": None})
            self.assertFalse(folder.exists())
            store = NewsStore(path)
            try:
                for number in range(10):
                    store.record_push("qq", bool(number % 2), "仅用于测试的正文", "测试错误")
            finally:
                store.close()
            plan = NewsSchedule(root, folder / "schedule.sqlite")
            plan.configure({"action": "set", "time": "09:15"}, None)
            result = snapshot()
            self.assertEqual([event["id"] for event in result["events"]], list(range(10, 2, -1)))
            self.assertEqual(set(result["events"][0]), {"id", "created_at", "channel", "ok"})
            self.assertEqual(result["schedule"], {"hhmm": "09:15", "enabled": 1, "day": ""})


if __name__ == "__main__":
    unittest.main()
