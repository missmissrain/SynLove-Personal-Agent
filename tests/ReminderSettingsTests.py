"""功能：验证旧提醒设置一次性迁移与独立禁用策略；仅临时配置，不访问数据库或通道。"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from pluginService.plugins.reminders.LegacyReminderSettings import LegacyReminderSettings
from pluginService.plugins.reminders.ReminderTick import ReminderTick


class ReminderSettingsTests(unittest.TestCase):
    """旧禁用不能变成启用；迁完后新闻配置不再影响提醒。"""

    def test_disabled_snapshot_is_preserved_and_runtime_is_independent(self):
        """无参数；迁旧false后修改新闻不改提醒，显式启用独立配置才允许调用到期规则。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old = root / 'newsDigest/config/newsDigest.json'
            old.parent.mkdir(parents=True)
            old.write_text(json.dumps({'push': {'enabled': False}}), encoding='utf-8')
            app = Mock()
            app.plugin.return_value.fire_due.return_value = 3
            tick = ReminderTick(root, app=app)
            self.assertEqual(tick.fire_due(), 0)
            config = root / 'reminders/config/reminderConfig.json'
            before = config.read_bytes()
            old.write_text(json.dumps({'push': {'enabled': True}}), encoding='utf-8')
            self.assertEqual(tick.fire_due(), 0)
            self.assertEqual(config.read_bytes(), before)
            with patch.dict(os.environ, {'SYNLOVE_REMINDERS_CONFIG': str(config)}):
                app.plugin.assert_not_called()
                old.unlink()
                config.write_text(json.dumps({'push': {'enabled': True}}), encoding='utf-8')
                self.assertEqual(tick.fire_due(), 3)
                app.plugin.assert_called_once_with('reminders')

    def test_custom_existing_config_is_never_overwritten(self):
        """无参数；目标配置已存在时不读旧新闻、不开数据库，也不覆盖用户设置。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / 'custom.json'
            target.write_text('{"push":{"enabled":false}}', encoding='utf-8')
            before = target.read_bytes()
            self.assertEqual(LegacyReminderSettings(root).ensure_config(target), target)
            self.assertEqual(target.read_bytes(), before)
            self.assertFalse((root / 'runtime/reminders.db').exists())

    def test_bad_legacy_or_runtime_flag_fails_closed(self):
        """无参数；错误类型不能被当成真而触发通知，也不能写出有歧义的新配置。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old = root / 'newsDigest/config/newsDigest.json'
            old.parent.mkdir(parents=True)
            old.write_text('{"push":{"enabled":"false"}}', encoding='utf-8')
            target = root / 'new.json'
            with self.assertRaisesRegex(ValueError, '不能静默启用'):
                LegacyReminderSettings(root).ensure_config(target)
            self.assertFalse(target.exists())
            app = Mock()
            with patch.dict(os.environ, {'SYNLOVE_REMINDERS_CONFIG': str(old)}):
                with self.assertRaisesRegex(ValueError, '布尔'):
                    ReminderTick(root, app=app).fire_due()
            app.plugin.assert_not_called()
