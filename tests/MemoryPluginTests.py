"""功能：验证记忆插件公共入口直接使用插件自身存储实现。
实现：使用临时目录执行写入与读取，确保不会启动旧 memory 服务或依赖跨服务转发。
注册参数：无；测试通过临时项目根目录注入记忆存储位置。
"""
import tempfile
import json
import os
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
            config = root / "Services.json"
            config.write_text(json.dumps({"version": 1, "services": {"plugins": {
                "baseURL": "http://127.0.0.1:8830", "management": "external",
                "timelineDir": "timeline", "graphDir": "graph"}}}), encoding="utf-8")
            entry = {"id": "memory-plugin-test", "role": "user", "text": "插件入口"}
            with patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(config)}), \
                 patch("microServices.ServiceManager.ServiceManager.ensure_service",
                       side_effect=AssertionError("不应启动旧 memory 服务")) as ensure:
                result = Plugin(root).handle("memory_append", {"entry": entry})
                self.assertTrue(result["structuredContent"]["written"])
                days = Plugin(root).handle("memory_days", {"limit": 1})
            ensure.assert_not_called()
            self.assertEqual(len(days["structuredContent"]["days"]), 1)

    def test_registered_memory_paths_are_the_plugin_paths(self):
        """directory 为临时配置根；插件应使用自身服务登记的自定义目录。"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "Services.json"
            config.write_text(json.dumps({"version": 1, "services": {"plugins": {
                "baseURL": "http://127.0.0.1:8830", "management": "external",
                "timelineDir": "owned/timeline", "graphDir": "owned/graph"}}}), encoding="utf-8")
            with patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(config),
                                      "SYNLOVE_MEMORY_TIMELINE_DIR": "",
                                      "SYNLOVE_MEMORY_GRAPH_DIR": ""}):
                result = Plugin(root).handle("memory_append", {"entry": {
                    "id": "registered-memory", "role": "user", "text": "目录归属"}})
                self.assertTrue(result["structuredContent"]["written"])
                Plugin(root).handle("graph_ensure_center", {})
            self.assertEqual(len(list((root / "owned/timeline/days").glob("*.jsonl"))), 1)
            self.assertTrue((root / "owned/graph").exists())
            self.assertFalse((root / "runtime").exists())

    def test_missing_storage_registration_fails(self):
        """root 为临时项目根；缺失存储目录时拒绝生成隐式运行库。"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "Services.json"
            config.write_text(json.dumps({"version": 1, "services": {"plugins": {
                "baseURL": "http://127.0.0.1:8830", "management": "external"}}}), encoding="utf-8")
            with patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(config),
                                      "SYNLOVE_MEMORY_TIMELINE_DIR": "",
                                      "SYNLOVE_MEMORY_GRAPH_DIR": ""}):
                with self.assertRaisesRegex(ValueError, "timelineDir 和 graphDir"):
                    Plugin(root)
            self.assertFalse((root / "runtime").exists())

