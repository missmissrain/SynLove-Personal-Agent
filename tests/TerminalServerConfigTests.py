"""功能：验证服务器终端配置从设备仓库迁到主仓。
实现：在临时目录校验相对路径展开、旧文件备份及新旧冲突保护。
注册参数：无；不读取真实密钥。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from terminalService.TerminalServerConfig import TerminalServerConfig


class TerminalServerConfigTests(unittest.TestCase):
    """检查服务器私有配置唯一归属。"""

    def test_migrate_relative_paths_and_remove_old(self):
        """无参数；迁入主仓后原路径转绝对，旧副本有备份再删除。"""
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            root, component = base / "agent", base / "terminal"
            old = component / "config/ServerConfig.json"
            old.parent.mkdir(parents=True)
            old.write_text(json.dumps({"keyPath": "privateKeys/ServerKey.pem",
                                       "runtimeDir": "runtime/server", "adminPort": 17864}),
                           encoding="utf-8")
            store = TerminalServerConfig(root, component)
            result = store.migrate()
            self.assertFalse(old.exists())
            self.assertEqual(store.read()["keyPath"], str((component / "privateKeys/ServerKey.pem").resolve()))
            self.assertTrue((Path(result["backup"]) / "ServerConfig.json").is_file())

    def test_conflict_retains_old(self):
        """无参数；主仓已有不同配置时，不覆盖也不删除设备仓库文件。"""
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            root, component = base / "agent", base / "terminal"
            old = component / "config/ServerConfig.json"
            new = root / "config/terminal/ServerConfig.json"
            old.parent.mkdir(parents=True)
            new.parent.mkdir(parents=True)
            old.write_text('{"adminPort":17864}', encoding="utf-8")
            new.write_text('{"adminPort":18864}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "冲突"):
                TerminalServerConfig(root, component).migrate()
            self.assertTrue(old.is_file())
            self.assertEqual(json.loads(new.read_text(encoding="utf-8"))["adminPort"], 18864)

    def test_write_failure_keeps_old_and_backup(self):
        """无参数；新配置写盘失败时保留原文件，并先留下可恢复的备份。"""
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            root, component = base / "agent", base / "terminal"
            old = component / "config/ServerConfig.json"
            old.parent.mkdir(parents=True)
            old.write_text('{"adminPort":17864}', encoding="utf-8")
            with patch("terminalService.TerminalServerConfig.AtomicJson.write", side_effect=OSError("disk")):
                with self.assertRaises(OSError):
                    TerminalServerConfig(root, component).migrate()
            self.assertTrue(old.is_file())
            self.assertFalse((root / "config/terminal/ServerConfig.json").exists())
            backups = list((root / "备份").glob("TerminalServerConfigv1.0-*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual((backups[0] / "ServerConfig.json").read_bytes(), old.read_bytes())


if __name__ == "__main__":
    unittest.main()
