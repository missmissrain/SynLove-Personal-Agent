"""功能：真实验证Core通用入口与平台连接、Agent/模型冷启动解耦。
实现：真实Cordis和本机HTTP，源码/产物各一次；不读取用户profile或发微信/QQ。
注册参数：Node由PATH提供，所有新产物须在统一测试前真实重建。
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class CoreConversationTests(unittest.TestCase):
    """独立启动、非浏览器边界与生命周期释放的真实进程回归。"""

    def test_source_and_built_start_without_channels_or_model_request(self):
        """Channels返回503时Core仍提供轻量身份；请求不启动Agent/模型，退出释放监听。"""
        root = Path(__file__).resolve().parents[1]
        for mode in ("source", "built"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                result = subprocess.run([shutil.which("node") or "node", "--no-warnings", "--experimental-transform-types",
                    str(root / "tests/CoreConversationFixture.mjs"), mode, folder], cwd=root,
                    env={**os.environ, "DSH_HOME": str(Path(folder) / "home")},
                    capture_output=True, encoding="utf-8", timeout=25)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout), {"ok": True, "mode": mode,
                                 "agents": 0, "models": 0, "released": True})
