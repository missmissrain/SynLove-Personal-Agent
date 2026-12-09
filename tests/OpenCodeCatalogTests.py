"""功能：验证 OpenCode 兼容适配器 CLI 从服务目录读取上游地址。

实现：替换目录与适配器启动类，覆盖默认目录地址和显式地址覆盖。
注册参数：无；测试方法通过 argv 注入参数。
"""

import sys
import unittest
from unittest.mock import MagicMock, patch


class OpenCodeCatalogTests(unittest.TestCase):
    """OpenCode CLI 的服务目录边界回归。"""

    def test_cli_uses_catalog_upstream(self):
        """验证未指定上游时读取 opencode 目录项。"""
        from opencodeService import OpenAiAdapter
        catalog = MagicMock()
        catalog.return_value.get_service.return_value = {
            "baseURL": "http://127.0.0.1:19496"
        }
        adapter = MagicMock()
        runner = OpenAiAdapter.OpenAiAdapter.run_cli
        with patch.object(OpenAiAdapter, "ServiceCatalog", catalog), \
             patch.object(OpenAiAdapter, "OpenAiAdapter", adapter), \
             patch.object(sys, "argv", ["OpenAiAdapter", "--port", "19495"]):
            runner()
        self.assertEqual(adapter.call_args.args[2], "http://127.0.0.1:19496")
        adapter.return_value.serve_forever.assert_called_once_with()

    def test_cli_accepts_explicit_upstream(self):
        """验证显式上游地址覆盖服务目录。"""
        from opencodeService import OpenAiAdapter
        adapter = MagicMock()
        runner = OpenAiAdapter.OpenAiAdapter.run_cli
        with patch.object(OpenAiAdapter, "OpenAiAdapter", adapter), \
             patch.object(sys, "argv", ["OpenAiAdapter", "--port", "19495", "--upstream", "http://127.0.0.1:19497"]):
            runner()
        self.assertEqual(adapter.call_args.args[2], "http://127.0.0.1:19497")


if __name__ == "__main__":
    unittest.main()
