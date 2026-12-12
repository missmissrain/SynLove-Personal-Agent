"""功能：验证通道凭据从共享模型文件迁移到 Channels 私有文件。
实现：使用临时配置和真实原子写盘覆盖保留其他服务字段、备份与失败保护。
注册参数：无；测试不访问生产凭据或网络。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from channels.ChannelCredentialMigration import ChannelCredentialMigration


class ChannelCredentialMigrationTests(unittest.TestCase):
    """共享配置退役时只清理已迁移的通道字段。"""

    def test_migration_preserves_models_and_other_secrets(self):
        """无参数；完成迁移后新凭据可读、旧字段清除且备份存在。"""
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                "SYNLOVE_MODEL_CONFIG_DIR": folder}):
            root = Path(folder)
            config = root / "modelConfig.json"
            secret = root / "secrets.json"
            config.write_text(json.dumps({"providers": {"fixture": {}}, "weixin": {
                "baseURL": "https://example.test", "botId": "bot", "tokenEnv": "WEIXIN_TOKEN"}}),
                encoding="utf-8")
            secret.write_text(json.dumps({"providers": {"fixture": {"apiKey": "model-key"}},
                                         "weixin": {"token": "weixin-key"},
                                         "qq": {"appId": "qq-id", "clientSecret": "qq-key"}}), encoding="utf-8")
            migration = ChannelCredentialMigration(root)
            result = migration.migrate()
            self.assertTrue(result["ok"])
            self.assertEqual(result["retiredFiles"], 2)
            self.assertEqual(json.loads(config.read_text(encoding="utf-8")), {
                "providers": {"fixture": {}}})
            self.assertEqual(json.loads(secret.read_text(encoding="utf-8")), {
                "providers": {"fixture": {"apiKey": "model-key"}}})
            self.assertEqual(migration.weixin.bootstrap()["token"], "weixin-key")
            self.assertEqual(migration.qq.read()["appId"], "qq-id")
            record = json.loads((Path(result["backup"]) / "备份记录.json").read_text(encoding="utf-8"))
            self.assertEqual({Path(item["source"]).name for item in record["files"]},
                             {"modelConfig.json", "secrets.json", "WeixinConfig.json",
                              "WeixinSecrets.json", "QqCredentials.json"})
            self.assertTrue((Path(result["backup"]) / "版本说明.md").is_file())
            self.assertEqual(migration.migrate()["retiredFiles"], 0)

    def test_incomplete_weixin_preserves_legacy_files(self):
        """无参数；缺少微信身份时拒绝清理旧文件。"""
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                "SYNLOVE_MODEL_CONFIG_DIR": folder}):
            root = Path(folder)
            config = root / "modelConfig.json"
            secret = root / "secrets.json"
            config.write_text('{"weixin":{"baseURL":"https://example.test"}}', encoding="utf-8")
            secret.write_text('{"weixin":{"token":"fixture"}}', encoding="utf-8")
            before = (config.read_bytes(), secret.read_bytes())
            with self.assertRaisesRegex(ValueError, "微信历史凭据"):
                ChannelCredentialMigration(root).migrate()
            self.assertEqual((config.read_bytes(), secret.read_bytes()), before)

    def test_conflicting_private_credentials_preserve_legacy_files(self):
        """无参数；已有私有凭据与旧字段不一致时拒绝清理历史数据。"""
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                "SYNLOVE_MODEL_CONFIG_DIR": folder}):
            root = Path(folder)
            config = root / "modelConfig.json"
            secret = root / "secrets.json"
            config.write_text('{"weixin":{"botId":"old-bot"}}', encoding="utf-8")
            secret.write_text('{"weixin":{"token":"old-token"}}', encoding="utf-8")
            private = root / "config/channels"
            private.mkdir(parents=True)
            (private / "WeixinConfig.json").write_text(
                '{"weixin":{"botId":"new-bot"}}', encoding="utf-8")
            (private / "WeixinSecrets.json").write_text(
                '{"weixin":{"token":"old-token"}}', encoding="utf-8")
            before = (config.read_bytes(), secret.read_bytes())
            with self.assertRaisesRegex(ValueError, "微信新旧凭据冲突"):
                ChannelCredentialMigration(root).migrate()
            self.assertEqual((config.read_bytes(), secret.read_bytes()), before)

    def test_conflicting_qq_sources_preserve_legacy_files(self):
        """无参数；两个历史 QQ 文件互相冲突时不删除任何凭据。"""
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                "SYNLOVE_MODEL_CONFIG_DIR": folder}):
            root = Path(folder)
            secret = root / "secrets.json"
            qq = root / "qqCredentials.json"
            secret.write_text('{"qq":{"appId":"old","clientSecret":"first"}}',
                              encoding="utf-8")
            qq.write_text('{"appId":"old","clientSecret":"second"}', encoding="utf-8")
            before = (secret.read_bytes(), qq.read_bytes())
            with self.assertRaisesRegex(ValueError, "QQ 新旧凭据冲突"):
                ChannelCredentialMigration(root).migrate()
            self.assertEqual((secret.read_bytes(), qq.read_bytes()), before)


if __name__ == "__main__":
    unittest.main()
