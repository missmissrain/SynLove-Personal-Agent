"""功能：验证 Channels 投递目标只从所属配置读取。
实现：使用临时配置文件，不访问 QQ 或网络。注册参数：无。
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from channels.ChannelTargetConfig import ChannelTargetConfig


class ChannelTargetConfigTests(unittest.TestCase):
    """验证独立通道目标配置不会被插件配置覆盖。"""

    def test_independent_target_wins_over_legacy(self):
        """root 为临时根；新 Channels 配置存在时应优先于旧新闻配置。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config").mkdir()
            (root / "config/channelTargets.json").write_text(
                json.dumps({"qq": {"userOpenid": "new-user", "allowWakeupFallback": False}}),
                encoding="utf-8")
            legacy = root / "newsDigest/config/newsDigest.json"
            legacy.parent.mkdir(parents=True)
            legacy.write_text(json.dumps({"push": {"userOpenid": "old-user"}}), encoding="utf-8")
            self.assertEqual(ChannelTargetConfig(root).read("qq"),
                             {"userOpenid": "new-user", "allowWakeupFallback": False})

    def test_legacy_and_environment_are_not_runtime_sources(self):
        """root 为临时根；旧新闻配置和环境变量只能经显式迁移导入。"""
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"QQ_OWNER_OPENID": "env-user"}):
            root = Path(folder)
            self.assertEqual(ChannelTargetConfig(root).read("qq"), {})
            legacy = root / "newsDigest/config/newsDigest.json"
            legacy.parent.mkdir(parents=True)
            legacy.write_text(json.dumps({"push": {"userOpenid": "old-user"}}), encoding="utf-8")
            self.assertEqual(ChannelTargetConfig(root).read("qq"), {})

    def test_invalid_owned_config_is_not_hidden(self):
        """root 为临时根；Channels 文件损坏时必须显式失败。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "config").mkdir()
            (root / "config/channelTargets.json").write_text("[1]", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "JSON 对象"):
                ChannelTargetConfig(root).read("qq")

    def test_invalid_owned_target_and_wakeup_flag_fail_explicitly(self):
        """私有目标字段存在但损坏时拒绝按空目标或默认召回处理。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "config/channelTargets.json"
            path.parent.mkdir()
            path.write_text('{"qq":{"userOpenid":""}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "目标配置无效"):
                ChannelTargetConfig(root).read("qq")
            path.write_text('{"qq":{"userOpenid":"owner","allowWakeupFallback":"false"}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "布尔值"):
                ChannelTargetConfig(root).read("qq")

