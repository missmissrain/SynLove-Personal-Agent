"""功能：验证 QQ 收件人从新闻插件配置迁入 Channels。
实现：临时目录覆盖复制、冲突、重复执行和空目标清理；不访问真实配置。
注册参数：无。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from channels.ChannelTargetMigration import ChannelTargetMigration


class ChannelTargetMigrationTests(unittest.TestCase):
    """验证迁移只删除新闻的通道目标字段。"""

    def test_migrate_and_repeat(self):
        """无参数；检查新目标、旧策略保留、备份及重复执行。"""
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"QQ_OWNER_OPENID": ""}):
            root = Path(folder)
            old = root / "newsDigest/config/newsDigest.json"
            old.parent.mkdir(parents=True)
            old.write_text(json.dumps({"interest": "科技", "push": {"channel": "qq",
                "enabled": True, "userOpenid": "owner", "allowWakeupFallback": False}}),
                encoding="utf-8")
            migration = ChannelTargetMigration(root)
            result = migration.migrate()
            self.assertTrue(result["migrated"])
            self.assertEqual(json.loads((root / "config/channelTargets.json").read_text(
                encoding="utf-8"))["qq"], {"userOpenid": "owner", "allowWakeupFallback": False})
            self.assertEqual(json.loads(old.read_text(encoding="utf-8")),
                {"interest": "科技", "push": {"channel": "qq", "enabled": True}})
            self.assertTrue((Path(result["backup"]) / "newsDigest.json").is_file())
            self.assertFalse(migration.migrate()["migrated"])

    def test_conflict_preserves_old(self):
        """无参数；新旧接收人不同时拒绝删除旧字段。"""
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"QQ_OWNER_OPENID": ""}):
            root = Path(folder)
            old = root / "newsDigest/config/newsDigest.json"
            old.parent.mkdir(parents=True)
            old.write_text('{"push":{"userOpenid":"old"}}', encoding="utf-8")
            new = root / "config/channelTargets.json"
            new.parent.mkdir()
            new.write_text('{"qq":{"userOpenid":"new"}}', encoding="utf-8")
            before = (old.read_bytes(), new.read_bytes())
            with self.assertRaisesRegex(ValueError, "冲突"):
                ChannelTargetMigration(root).migrate()
            self.assertEqual((old.read_bytes(), new.read_bytes()), before)

    def test_environment_only_is_copied_into_owned_config(self):
        """无参数；旧文件缺失但环境变量存在时迁入唯一 Channels 文件。"""
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"QQ_OWNER_OPENID": "env-owner"}):
            root = Path(folder)
            result = ChannelTargetMigration(root).migrate()
            self.assertTrue(result["migrated"])
            self.assertEqual(json.loads((root / "config/channelTargets.json").read_text(
                encoding="utf-8"))["qq"]["userOpenid"], "env-owner")
            self.assertFalse(ChannelTargetMigration(root).migrate()["migrated"])


if __name__ == "__main__":
    unittest.main()
