"""功能：验证 selfMemory MCP 只通过记忆服务读取时间线。
实现：使用替身 MemoryClient，覆盖分页读取、过滤、搜索和 JSON-RPC 协议。
注册参数：无；测试不连接真实记忆服务、不读取本地会话文件。
"""

import time
import unittest
from pathlib import Path
from unittest.mock import patch

from selfMemory.mcp import selfMemoryMcp


class FakeMemoryClient:
    """提供可控时间线分页结果的记忆服务替身。"""

    def __init__(self, entries):
        """entries 为按时间升序排列的记忆条目。"""
        self.entries = entries
        self.calls = []

    def read_entries(self, since, until=None):
        """返回时间线条目并记录服务调用参数。"""
        self.calls.append((since, until))
        yield from self.entries


class SelfMemoryMcpTests(unittest.TestCase):
    """验证 selfMemory MCP 的服务所有权和响应行为。"""

    def setUp(self):
        """准备包含注入提示、预演记录和真实对话的替身时间线。"""
        now = int(time.time() * 1000)
        self.client = FakeMemoryClient([
            {"ts": now - 3, "role": "user", "text": "Time sampled while preparing turn"},
            {"ts": now - 2, "role": "rehearsal", "text": "不应出现在自我记忆"},
            {"ts": now - 1, "role": "user", "text": "请记住这条消息", "channel": "qq"},
            {"ts": now, "role": "assistant", "text": "好的，我记住了", "channel": "qq"},
        ])

    def test_collect_uses_remote_client_and_filters_non_dialogue(self):
        """collect 应调用远程时间线并过滤注入提示与预演条目。"""
        rows = selfMemoryMcp.collect(1, self.client)
        self.assertEqual([row["role"] for row in rows], ["user", "assistant"])
        self.assertEqual(rows[0]["channel"], "qq")
        self.assertEqual(len(self.client.calls), 1)

    def test_tools_search_and_recent_use_same_service(self):
        """recent/search 应复用服务数据且保留通道和上下文。"""
        recent = selfMemoryMcp.tool_recent({"limit": 1, "channel": "qq"}, self.client)
        search = selfMemoryMcp.tool_search({"query": "记住 消息", "limit": 2}, self.client)
        self.assertIn("好的，我记住了", recent)
        self.assertIn("请记住这条消息", search)

    def test_json_rpc_unknown_tool_is_error(self):
        """未知工具必须返回 MCP 业务错误，不读取本地文件。"""
        reply = selfMemoryMcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                      "params": {"name": "unknown", "arguments": {}}}, self.client)
        self.assertTrue(reply["result"]["isError"])

    def test_default_client_receives_project_root(self):
        """无注入客户端时 selfMemory 必须把项目根传给 MemoryClient。"""
        with patch("selfMemory.mcp.selfMemoryMcp.MemoryClient") as factory:
            factory.return_value.read_entries.return_value = iter([])
            selfMemoryMcp.collect(1)
            factory.assert_called_once_with(root=Path(selfMemoryMcp.PROJECT_ROOT))


if __name__ == "__main__":
    unittest.main()
