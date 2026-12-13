"""功能：验证Core追加装配、静态通道退役及配置保留。
实现：真实临时YAML/JSON文件，不启动业务或读取生产配置；统一测试阶段执行。
注册参数：无。
"""
import json
import tempfile
import unittest
from pathlib import Path

from coreService.CoreRuntimeRegistration import CoreRuntimeRegistration


class CoreRuntimeRegistrationTests(unittest.TestCase):
    """Core入口与微信配置独立，不能重复启用平台适配器。"""

    def test_alias_retirement_preserves_js_and_persona_bytes(self):
        """旧通道别名必须禁用；JS凭据表达式不能求值或写入新入口，用户配置原字节不变。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            profile = root / "profile.yml"
            source = ("- insert:\n  - id: private-alias\n    name: '@deepseek-ai/dsh-webhook-weixin'\n"
                      "    config:\n      token: !!js process.env.PRIVATE_BOT_TOKEN\n"
                      "  - id: persona\n    name: persona-plugin\n    config:\n      text: 欣爱\n").encode()
            profile.write_bytes(source)
            home = root / "home"
            home.mkdir()
            (home / "cordis.patch.yml").write_text(
                "- insert:\n  - id: qq-alias\n    name: '@deepseek-ai/dsh-webhook-qq'\n", encoding="utf-8")
            runtime = CoreRuntimeRegistration(root, profile, home)
            path = runtime.build_patch()
            value = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(profile.read_bytes(), source)
            self.assertTrue(next(row for row in value if row.get("id") == "private-alias")["disabled"])
            self.assertTrue(next(row for row in value if row.get("id") == "qq-alias")["disabled"])
            entry = value[-1]["insert"][0]
            self.assertEqual(entry["name"], (root / "backend/packages/core/synlove-core/lib/index.js").as_uri())
            self.assertEqual(entry["config"], {"root": str(root)})
            self.assertNotIn("PRIVATE_BOT_TOKEN", path.read_text(encoding="utf-8"))
            before = path.read_bytes()
            runtime.build_patch()
            self.assertEqual(path.read_bytes(), before)

    def test_unconfigured_channels_do_not_remove_core_entry(self):
        """无通道profile也生成Core入口，不要求微信token、QQ凭据或平台在线。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            value = json.loads(CoreRuntimeRegistration(root, root / "absent.yml", root / "home")
                               .build_patch().read_text(encoding="utf-8"))
            self.assertEqual(value[-1]["insert"][0]["id"], "synlove-core-conversation")

    def test_unnamed_legacy_channel_is_explicitly_rejected(self):
        """没有ID的旧通道无法安全禁用；明确失败，不让两套通道并存。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "legacy.yml"
            path.write_text("- insert:\n  - name: '@deepseek-ai/dsh-webhook-qq'\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "显式ID"):
                CoreRuntimeRegistration(root, path, root / "home").build_patch()
