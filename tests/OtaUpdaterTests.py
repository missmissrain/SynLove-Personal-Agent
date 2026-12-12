"""功能：安装包分发入口的契约测试——摘要、推送目标与安装指令。

注册参数：无；使用临时包与桩对象，不访问网络、不接触真实终端。
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from terminalService.OtaUpdater import OtaUpdater


class OtaUpdaterTests(unittest.TestCase):
    """推送与安装必须走同一份摘要，且目标路径固定。"""

    def _updater(self, content=b"apk-bytes"):
        """content 为伪造包内容；返回指向临时包的实例。"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        apk = Path(tmp.name) / "app-debug.apk"
        apk.write_bytes(content)
        return OtaUpdater("phone", apk, root=tmp.name)

    def test_digest_matches_content(self):
        updater = self._updater(b"abc")
        self.assertEqual(updater.digest(), __import__("hashlib").sha256(b"abc").hexdigest())

    def test_push_uses_artifact_transport_and_target(self):
        updater = self._updater()
        uploads = []

        class _Artifacts:
            def upload_file(self, device, path, target):
                uploads.append((device, target))

        with patch.object(OtaUpdater, "artifacts", return_value=_Artifacts()):
            size, digest, seconds = updater.push()
        self.assertEqual(size, len(b"apk-bytes"))
        self.assertEqual(uploads, [("phone", "cache/update.apk")])
        self.assertEqual(digest, updater.digest())
        self.assertGreaterEqual(seconds, 0)

    def test_install_sends_expected_command(self):
        updater = self._updater()
        calls = []

        class _Gateway:
            def dispatch(self, device, kind, command, wait_seconds=None):
                calls.append((device, {"type": kind, **command}, wait_seconds))
                return {"ok": True, "ready": True}

        with patch.object(OtaUpdater, "gateway", return_value=_Gateway()):
            receipt = updater.install_cached("deadbeef")
        self.assertTrue(receipt["ok"])
        device, command, wait = calls[0]
        self.assertEqual(device, "phone")
        self.assertEqual(command["type"], "update")
        self.assertEqual(command["action"], "install")
        self.assertTrue(command["useCache"])
        self.assertEqual(command["sha256"], "deadbeef")
        self.assertGreaterEqual(wait, 60)

    def test_missing_apk_raises(self):
        updater = OtaUpdater("phone", Path("not-exist.apk"), root=".")
        with self.assertRaises(FileNotFoundError):
            updater.push()


if __name__ == "__main__":
    unittest.main()
