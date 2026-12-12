"""功能：验证控制台旧后台密钥只在 Models 确认后移除。
实现：临时私人配置与隔离 HTTP 替身，检查失败保留、迁移备份和其他密钥字段。
注册参数：无；不连接生产模型或真实密钥。
"""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.MigrateBackendCredential import MigrateBackendCredential


class BackendCredentialMigrationTests(unittest.TestCase):
    """旧密钥迁移必须先得到 Models 的确定回执。"""

    def test_failed_model_write_keeps_original_secret(self):
        """无参数；Models 拒绝写入时原文件不变且不产生假完成状态。"""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "config"
            config.mkdir()
            path = config / "secrets.json"
            path.write_text(json.dumps({"backendService": {"apiKey": "fixture"},
                                        "weixin": {"token": "preserve"}}), "utf-8")
            (config / "serviceConfig.json").write_text(json.dumps({"version": 1, "services": {
                "modelhub": {"baseURL": "http://127.0.0.1:8810", "management": "external"}}}), "utf-8")
            before = path.read_bytes()
            with patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(config / "serviceConfig.json")}), \
                    patch("tools.MigrateBackendCredential.JsonHttpClient") as client:
                client.return_value.request_json.side_effect = [
                    {"ok": True, "hasApiKey": False, "apiKey": ""}, RuntimeError("fixture")]
                with self.assertRaisesRegex(RuntimeError, "fixture"):
                    MigrateBackendCredential(root).migrate(True)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(config.glob("*.beforeModelMigration.*.bak")), [])

    def test_confirmed_transfer_removes_only_old_backend_key(self):
        """无参数；Models 回读一致后备份旧文件，保留微信等无关字段。"""
        with TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "config"
            config.mkdir()
            path = config / "secrets.json"
            path.write_text(json.dumps({"backendService": {"apiKey": "fixture"},
                                        "weixin": {"token": "preserve"}}), "utf-8")
            (config / "serviceConfig.json").write_text(json.dumps({"version": 1, "services": {
                "modelhub": {"baseURL": "http://127.0.0.1:8810", "management": "external"}}}), "utf-8")
            with patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(config / "serviceConfig.json")}), \
                    patch("tools.MigrateBackendCredential.JsonHttpClient") as client:
                client.return_value.request_json.side_effect = [
                    {"ok": True, "hasApiKey": False, "apiKey": ""}, {"ok": True},
                    {"ok": True, "hasApiKey": True, "apiKey": "fixture"}]
                result = MigrateBackendCredential(root).migrate(True)
            self.assertTrue(result["applied"])
            self.assertNotIn("apiKey", json.loads(path.read_text("utf-8")).get("backendService", {}))
            self.assertEqual(json.loads(path.read_text("utf-8"))["weixin"]["token"], "preserve")
            self.assertTrue(Path(result["backup"]).is_file())
