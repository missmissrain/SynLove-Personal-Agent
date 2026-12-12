"""功能：核对 Facts 观测凭据离线迁移、冲突拒绝和旧令牌清理。
实现：在临时项目配置中运行真实迁移器，不访问生产密钥。
注册参数：无；由 unittest 发现。
"""
import json
import tempfile
import unittest
from pathlib import Path

from tools.MigrateObservationSecrets import ObservationSecretMigration


class ObservationSecretMigrationTests(unittest.TestCase):
    """确认只搬运观测实际使用的凭据环境名。"""

    def setUp(self):
        """无参数；创建旧共享模型和观测配置。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        config = self.root / "config"
        config.mkdir()
        (config / "observationConfig.json").write_text(json.dumps({
            "relay": {"enabled": True, "apiKeyEnv": "RELAY_TOKEN"}}), encoding="utf-8")
        (config / "secrets.json").write_text(json.dumps({
            "relay": {"token": "private-relay-token"},
            "providers": {"p": {"apiKey": "model-secret"}}}), encoding="utf-8")
        (config / "modelConfig.json").write_text(json.dumps({
            "providers": {"p": {"apiKeyEnv": "MODEL_KEY"}}}), encoding="utf-8")

    def test_relay_token_moves_without_copying_model_key(self):
        """无参数；旧令牌移出共享文件，模型密钥仍由 Models 持有。"""
        migration = ObservationSecretMigration(self.root)
        self.assertEqual(migration.preview()["keys"], ["RELAY_TOKEN"])
        result = migration.apply()
        self.assertTrue(result["migrated"])
        target = json.loads((self.root / "config/facts/ObservationSecrets.json").read_text("utf-8"))
        old = json.loads((self.root / "config/secrets.json").read_text("utf-8"))
        self.assertEqual(target, {"RELAY_TOKEN": "private-relay-token"})
        self.assertNotIn("relay", old)
        self.assertEqual(old["providers"]["p"]["apiKey"], "model-secret")

    def test_conflict_preserves_both_files(self):
        """无参数；私有目标与旧令牌不一致时不覆盖任何一侧。"""
        target = self.root / "config/facts/ObservationSecrets.json"
        target.parent.mkdir()
        target.write_text(json.dumps({"RELAY_TOKEN": "another-token"}), encoding="utf-8")
        old_bytes = (self.root / "config/secrets.json").read_bytes()
        with self.assertRaises(ValueError):
            ObservationSecretMigration(self.root).apply()
        self.assertEqual((self.root / "config/secrets.json").read_bytes(), old_bytes)
        self.assertEqual(json.loads(target.read_text("utf-8"))["RELAY_TOKEN"], "another-token")
