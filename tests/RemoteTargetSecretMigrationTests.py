"""功能：验证终端 SSH 目标凭据迁移及冲突保护。
实现：仅在临时目录写入假密钥，核对新私有位置和旧字段清理。
注册参数：无；由 unittest 发现。
"""
import json
import tempfile
import unittest
from pathlib import Path

from tools.MigrateRemoteTargetSecrets import RemoteTargetSecretMigration


class RemoteTargetSecretMigrationTests(unittest.TestCase):
    """核查目标迁移保持其它服务密钥原状。"""

    def setUp(self):
        """无参数；创建隔离的旧共享密钥文件。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        config = self.root / "config"
        config.mkdir()
        self.old = config / "secrets.json"
        self.old.write_text(json.dumps({"remoteControl": {"targets": {
            "desk": {"privateKeyPath": "keys/desk.pem"}}},
            "providers": {"model": {"apiKey": "keep-me"}}}), encoding="utf-8")

    def test_moves_only_terminal_target(self):
        """无参数；私有文件取得目标，旧共享文件保留 Models 密钥。"""
        migration = RemoteTargetSecretMigration(self.root)
        self.assertEqual(migration.preview()["targets"], ["desk"])
        migration.apply()
        target = json.loads((self.root / "config/terminal/RemoteSecrets.json").read_text("utf-8"))
        old = json.loads(self.old.read_text("utf-8"))
        self.assertEqual(target["targets"]["desk"]["privateKeyPath"], "keys/desk.pem")
        self.assertNotIn("remoteControl", old)
        self.assertEqual(old["providers"]["model"]["apiKey"], "keep-me")

    def test_conflict_does_not_touch_old_file(self):
        """无参数；同名目标凭据不同时保留原件。"""
        target = self.root / "config/terminal/RemoteSecrets.json"
        target.parent.mkdir()
        target.write_text(json.dumps({"targets": {"desk": {"password": "other"}}}), encoding="utf-8")
        old_bytes = self.old.read_bytes()
        with self.assertRaises(ValueError):
            RemoteTargetSecretMigration(self.root).apply()
        self.assertEqual(self.old.read_bytes(), old_bytes)
