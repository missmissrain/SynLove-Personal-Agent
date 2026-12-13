"""功能：验证Core旧通道引用的显式清退、无关凭据保留及原字节回滚。
实现：只使用临时私有配置，不执行迁移生产凭据；统一测试阶段运行。
注册参数：无。
"""
import json
import tempfile
import unittest
from pathlib import Path

import yaml

from coreService.CoreCredentialPolicy import CoreCredentialPolicy
from tools.RetireCoreChannelCredentials import RetireCoreChannelCredentials


class CoreCredentialRetirementTests(unittest.TestCase):
    """自定义名称只能显式迁移，回滚不得覆盖后续合法修改。"""

    def test_preview_migration_and_exact_restore(self):
        """预览不写；迁移保留其他refs/records，回滚恢复原始BOM和换行。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            credentials = root / ".credentials.yaml"
            original = b'\xef\xbb\xbfrefs:\r\n  CUSTOM_BOT: fixture\r\n  OTHER_KEY: keep\r\nrecords: [{id: owner}]\r\n'
            credentials.write_bytes(original)
            tool = RetireCoreChannelCredentials(root, credentials)
            self.assertFalse(tool.migrate(["CUSTOM_BOT"])["applied"])
            self.assertEqual(credentials.read_bytes(), original)
            result = tool.migrate(["CUSTOM_BOT"], True)
            value = yaml.safe_load(credentials.read_text(encoding="utf-8"))
            self.assertEqual(value, {"refs": {"OTHER_KEY": "keep"}, "records": [{"id": "owner"}]})
            self.assertIn("CUSTOM_BOT", CoreCredentialPolicy(root).retired_refs())
            tool.restore(result["backup"])
            self.assertEqual(credentials.read_bytes(), original)
            self.assertFalse(CoreCredentialPolicy(root).path.exists())

    def test_changed_target_blocks_restore_and_reserved_refs_are_rejected(self):
        """目标发生后续写入时保留现场；公共服务鉴权引用不能当旧通道引用清理。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / ".credentials.yaml"
            path.write_text("refs: {CUSTOM_BOT: fixture}\n", encoding="utf-8")
            tool = RetireCoreChannelCredentials(root, path)
            result = tool.migrate(["CUSTOM_BOT"], True)
            path.write_text("refs: {NEW_KEY: new}\n", encoding="utf-8")
            before = path.read_bytes()
            with self.assertRaisesRegex(RuntimeError, "后续变更"):
                tool.restore(result["backup"])
            self.assertEqual(path.read_bytes(), before)
            with self.assertRaises(ValueError):
                tool.migrate(["SYNLOVE_FACTS_API_KEY"], True)

    def test_corrupt_policy_is_not_silently_ignored(self):
        """无效退役清单不能静默降级为默认引用。"""
        with tempfile.TemporaryDirectory() as folder:
            policy = CoreCredentialPolicy(folder)
            policy.path.parent.mkdir(parents=True)
            policy.path.write_text(json.dumps({"version": 1, "refs": "CUSTOM_BOT"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                policy.retired_refs()
