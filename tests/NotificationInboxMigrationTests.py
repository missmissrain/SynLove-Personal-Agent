"""功能：验证旧通知收件箱显式迁移时的预览、持久确认和失败保留。
实现：只用临时原件与协议边界替身，队列真实HTTP闭环另见QqOwnedRuntimeTests。
注册参数：无；本批只写用例，统一测试阶段运行。
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from channels.NotificationInboxMigration import NotificationInboxMigration


class NotificationInboxMigrationTests(unittest.TestCase):
    """原件不因预览或未确认入队而丢失，旧幂等键保持一致。"""

    def test_preview_and_confirmed_migration_keep_original_backup(self):
        """预览不启进程；实际迁移沿旧幂等键提交，持久确认后才删除原件。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            legacy = root / "old-inbox"
            legacy.mkdir()
            ident = "a" * 64
            source = legacy / (ident + ".json")
            original = json.dumps({"id": ident, "text": "隔离通知", "target": {"userOpenid": "fixture"}}).encode()
            source.write_bytes(original)
            tool = NotificationInboxMigration(root, legacy)
            with patch("channels.NotificationInboxMigration.ConnectorProcess.for_root") as actor:
                self.assertEqual(tool.migrate(), {"ok": True, "applied": False, "files": 1})
                actor.assert_not_called()
                self.assertEqual(source.read_bytes(), original)
                actor.return_value.call.return_value = {"ok": True, "value": {"id": "persisted"}}
                result = tool.migrate(True)
                self.assertEqual(actor.return_value.call.call_args.args[1]["reply"]["dedupeKey"], "backend-" + ident)
                self.assertFalse(source.exists())
                self.assertEqual((Path(result["backup"]) / source.name).read_bytes(), original)
                actor.return_value.close.assert_called_once()

    def test_failed_enqueue_does_not_remove_old_notification(self):
        """所属队列未确认时保留旧通知及备份，不将未知状态当成投递成功。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            legacy = root / "old-inbox"
            legacy.mkdir()
            source = legacy / ("b" * 64 + ".json")
            source.write_text(json.dumps({"id": "b" * 64, "text": "隔离通知",
                                         "target": {"userOpenid": "fixture"}}), encoding="utf-8")
            with patch("channels.NotificationInboxMigration.ConnectorProcess.for_root") as actor:
                actor.return_value.call.return_value = {"ok": False, "errorType": "Unavailable"}
                with self.assertRaises(RuntimeError):
                    NotificationInboxMigration(root, legacy).migrate(True)
            self.assertTrue(source.is_file())
