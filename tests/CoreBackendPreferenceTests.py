"""Core 后台连接偏好契约。

功能：验证控制台连接设置由 Core 原子保存且不接受凭据。
实现：使用临时项目根检查持久化与无效输入，不访问生产配置。
注册参数：无，由 unittest 统一回归阶段发现。
"""

import tempfile
import unittest
from pathlib import Path

from coreService.CoreBackendPreference import CoreBackendPreference


class CoreBackendPreferenceTests(unittest.TestCase):
    """覆盖后台偏好读写、字段收口与凭据拒绝。"""

    def test_save_and_read(self):
        """无参数；保存一次探测结果并从新实例读取同一份设置。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = CoreBackendPreference(root)
            row = {"mode": "remote", "host": "127.0.0.1", "protocol": "https",
                   "scanRadius": 4, "resolved": {"tts": {"port": 7862,
                       "endpoint": "https://127.0.0.1:7862", "checkedAt": "2026-12-12T00:00:00Z"}}}
            self.assertTrue(store.save(row)["ok"])
            self.assertEqual(CoreBackendPreference(root).read()["resolved"]["tts"]["port"], 7862)

    def test_secret_and_unknown_service_are_rejected(self):
        """无参数；密钥和非模型服务探测结果不能写入连接偏好。"""
        with tempfile.TemporaryDirectory() as folder:
            store = CoreBackendPreference(folder)
            base = {"mode": "local", "host": "127.0.0.1", "protocol": "http", "scanRadius": 12}
            with self.assertRaises(ValueError):
                store.save({**base, "apiKey": "private"})
            with self.assertRaises(ValueError):
                store.save({**base, "resolved": {"terminal": {"port": 17864}}})
            self.assertFalse(store.path.exists())
