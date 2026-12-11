"""功能：验证记忆插件公共入口直接使用插件自身存储实现。
实现：使用临时目录执行写入与读取，确保不会启动旧 memory 服务或依赖跨服务转发。
注册参数：无；测试通过临时项目根目录注入记忆存储位置。
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pluginService.plugins.memory.Plugin import Plugin


class MemoryPluginTests(unittest.TestCase):
    """验证记忆插件的唯一流水线。"""

    def test_public_pipeline_does_not_start_legacy_service(self):
        """root 为临时项目根；公共入口应直接写入并读取本地插件存储。"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry = {"id": "memory-plugin-test", "role": "user", "text": "插件入口"}
            with patch("microServices.ServiceManager.ServiceManager.ensure_service",
                       side_effect=AssertionError("不应启动旧 memory 服务")) as ensure:
                result = Plugin(root).handle("memory_append", {"entry": entry})
                self.assertTrue(result["structuredContent"]["written"])
                days = Plugin(root).handle("memory_days", {"limit": 1})
            ensure.assert_not_called()
            self.assertEqual(len(days["structuredContent"]["days"]), 1)

