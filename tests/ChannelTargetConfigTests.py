"""功能：验证 Channels 投递目标配置的归属、优先级和迁移期兼容。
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

    def test_legacy_and_environment_are_only_fallbacks(self):
        """root 为临时根；旧配置和环境变量只在独立配置缺失时兼容。"""
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"QQ_OWNER_OPENID": "env-user"}):
            root = Path(folder)
            self.assertEqual(ChannelTargetConfig(root).read("qq")["userOpenid"], "env-user")
            legacy = root / "newsDigest/config/newsDigest.json"
            legacy.parent.mkdir(parents=True)
            legacy.write_text(json.dumps({"push": {"userOpenid": "old-user"}}), encoding="utf-8")
            self.assertEqual(ChannelTargetConfig(root).read("qq")["userOpenid"], "old-user")

