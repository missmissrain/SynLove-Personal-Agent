"""功能：文件与安装包服务的契约测试——动作路由、上下载与更新分发。

注册参数：无；全部使用桩对象，不访问网络。
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from files.FileTransferService import FileTransferService


class _Client:
    """流式文件客户端桩。"""

    def execute_file(self, device, params, timeout=None):
        self.last = (device, params)
        return {"ok": True, "bytes": 7}


class _Updater:
    """安装包分发器桩。"""

    def __init__(self):
        self.pushed = 0
        self.installed = 0

    def push(self):
        self.pushed += 1
        return 10, "abc", 0.5

    def push_and_install(self):
        self.installed += 1
        return {"pushed": 10, "install": {"ok": True}}


class FileTransferServiceTests(unittest.TestCase):
    """动作必须白名单化，未知动作明确失败。"""

    def test_unknown_action(self):
        service = FileTransferService(".")
        self.assertFalse(service.handle("rm_rf", {})["ok"])

    def test_stat_passes_device_and_path(self):
        client = _Client()
        service = FileTransferService(".", client=client)
        result = service.handle("stat", {"device": "phone", "path": "cache/a.bin"})
        self.assertTrue(result["ok"])
        self.assertEqual(client.last, ("phone", {"action": "stat", "path": "cache/a.bin"}))

    def test_update_push_uses_updater(self):
        updater = _Updater()
        service = FileTransferService(".", updater=updater)
        result = service.handle("update_push", {"device": "phone"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["sha256"], "abc")
        self.assertEqual(updater.pushed, 1)

    def test_update_install_uses_updater(self):
        updater = _Updater()
        service = FileTransferService(".", updater=updater)
        result = service.handle("update_install", {"device": "phone"})
        self.assertTrue(result["result"]["install"]["ok"])
        self.assertEqual(updater.installed, 1)

    def test_upload_requires_existing_source(self):
        service = FileTransferService(".")
        self.assertFalse(service.handle("upload", {"device": "phone", "source": "missing.bin",
                                                   "target": "cache/x"})["ok"])


if __name__ == "__main__":
    unittest.main()
