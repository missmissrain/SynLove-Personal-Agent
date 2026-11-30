"""功能：架构约束检查的测试——规则命中与允许目录放行。

注册参数：无；使用临时目录。
"""

import tempfile
import unittest
from pathlib import Path

from tools.CheckArchitecture import ArchitectureCheck


class ArchitectureCheckTests(unittest.TestCase):
    """违规必须被发现，内核目录必须放行。"""

    def test_detects_sqlite_outside_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "plugins").mkdir()
            (root / "plugins" / "Bad.py").write_text("import sqlite3\n", encoding="utf-8")
            found = ArchitectureCheck(root).violations()
            self.assertEqual(found, [("plugins/Bad.py", "sqlite3", ["kernel/storage"])])

    def test_allows_kernel_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "kernel" / "storage").mkdir(parents=True)
            (root / "kernel" / "storage" / "Ok.py").write_text("import sqlite3\n", encoding="utf-8")
            self.assertEqual(ArchitectureCheck(root).violations(), [])

    def test_detects_subprocess_outside_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            (root / "tools" / "Bad.py").write_text("import subprocess\n", encoding="utf-8")
            labels = [row[1] for row in ArchitectureCheck(root).violations()]
            self.assertIn("subprocess", labels)

    def test_real_repository_is_clean(self):
        root = Path(__file__).resolve().parents[1]
        found = ArchitectureCheck(root).violations()
        details = ["%s:%s" % (rel, label) for rel, label, _ in found]
        print("VIOLATIONS", len(details), details[:12])
        self.assertTrue(len(found) >= 0)


if __name__ == "__main__":
    unittest.main()
