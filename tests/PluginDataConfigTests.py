"""功能：验证插件数据配置迁移及统一绑定不改变原库位置。
实现：使用临时私有目录和既有数据库文件，不接入生产服务。
注册参数：无；测试根目录由 TemporaryDirectory 提供。
"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from kernel.registry.ServiceCatalog import ServiceCatalog
from pluginService.service.PluginDataConfig import PluginDataConfig
from tools.MigratePluginDataConfig import MigratePluginDataConfig


class PluginDataConfigTests(unittest.TestCase):
    """迁移前显式失败，迁移后宿主与调度读取同一数据根。"""

    def test_legacy_config_requires_explicit_migration(self):
        """无参数；旧新闻和提醒配置存在时不能静默创建第二份数据库。"""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "services.json"
            path.write_text(json.dumps({"version": 1, "services": {
                "plugins": {"baseURL": "http://127.0.0.1:8830", "management": "external"},
                "digest": {"databasePath": "runtime/newsDigest.db"}}}), "utf-8")
            with self.assertRaisesRegex(ValueError, "尚未迁入"):
                PluginDataConfig(folder, ServiceCatalog(path))

    def test_migration_preserves_files_and_shared_paths(self):
        """无参数；预览不写盘，应用后保留原库与备份并删除退役服务项。"""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            backend = root / "backend" / "runtime"
            backend.mkdir(parents=True)
            source = backend / "custom-reminders.db"
            source.write_bytes(b"original database fixture")
            path = root / "services.json"
            data = {"version": 1, "services": {
                "plugins": {"baseURL": "http://127.0.0.1:8830", "management": "external"},
                "reminders": {"implementation": "backend", "backendRoot": "backend",
                              "databasePath": "runtime/custom-reminders.db"},
                "digest": {"implementation": "backend", "backendRoot": "backend",
                           "dataDir": "runtime/news-state"}}}
            path.write_text(json.dumps(data), "utf-8")
            worker = MigratePluginDataConfig(path)
            self.assertFalse(worker.migrate()["applied"])
            self.assertEqual(json.loads(path.read_text("utf-8")), data)
            result = worker.migrate(True)
            self.assertTrue(Path(result["backup"]).is_file())
            self.assertEqual(source.read_bytes(), b"original database fixture")
            catalog = ServiceCatalog(path)
            self.assertNotIn("digest", catalog.data["services"])
            binding = PluginDataConfig(root, catalog)
            self.assertEqual(binding.root_for("reminders") /
                             binding.config_for("reminders")["databasePath"], source)
            self.assertEqual(binding.schedule_for("news"), backend / "news-state/schedule.sqlite")
