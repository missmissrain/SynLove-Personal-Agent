"""功能：验证真实归档类型补件的版本、摘要、写入边界及不覆盖契约。
实现：创建临时npm形态归档和实际文件，不联网、不访问真实依赖或运行数据。
注册参数：无，由unittest发现；临时根在每项测试结束后清理。
"""
import base64
import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from tools.RestoreHarnessTypes import RestoreHarnessTypes


class HarnessTypesRestoreTests(unittest.TestCase):
    """验证物料恢复在完整预检后只写声明与许可证，不写可执行代码。"""

    def setUp(self):
        """无参数；创建独立开发根和物料目录。"""
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.packages = self.root / "packages"
        self.packages.mkdir()
        self.restore = RestoreHarnessTypes(self.root)

    def create_package(self, name="fixture", version="1.0.0"):
        """name/version为包身份；返回真实归档索引，内含声明、运行JS及越界条目。"""
        target = self.root / "backend/node_modules" / name
        target.mkdir(parents=True)
        meta = json.dumps({"name": name, "version": version}).encode()
        (target / "package.json").write_bytes(meta)
        archive = self.packages / (name + ".tgz")
        with tarfile.open(archive, "w:gz") as stream:
            entries = {"package/package.json": meta,
                       "package/lib/index.d.ts": b"export declare const version: string;\n",
                       "package/LICENSE": b"MIT fixture\n", "package/lib/index.js": b"throw Error('must not copy');",
                       "package/../../Escape.d.ts": b"must not leave package"}
            for path, data in entries.items():
                item = tarfile.TarInfo(path)
                item.size = len(data)
                stream.addfile(item, io.BytesIO(data))
        integrity = "sha512-" + base64.b64encode(hashlib.sha512(archive.read_bytes()).digest()).decode()
        return {"name": name, "version": version, "filename": archive.name, "integrity": integrity}, target

    def run_restore(self, rows):
        """rows为物料索引；通过正式公开入口处理，不替换校验或写入方法。"""
        index = self.root / "Index.json"
        index.write_text(json.dumps(rows), "utf-8")
        return self.restore.run_restore(index, self.packages)

    def test_restore_only_declarations_and_preserve_local_files(self):
        """无参数；恢复声明和许可证，不复制JS或路径穿越条目，并保留已有本地定制。"""
        row, target = self.create_package()
        result = self.run_restore({"version": 1, "packages": [row]})
        self.assertEqual(result["restored"], 2)
        self.assertTrue((target / "lib/index.d.ts").is_file())
        self.assertFalse((target / "lib/index.js").exists())
        self.assertFalse((self.root / "backend/Escape.d.ts").exists())
        (target / "lib/index.d.ts").write_text("local extension\n", "utf-8")
        self.assertEqual(self.run_restore([row])["restored"], 0)
        self.assertEqual((target / "lib/index.d.ts").read_text("utf-8"), "local extension\n")

    def test_bad_integrity_in_second_package_prevents_all_writes(self):
        """无参数；第二包物料错误时，第一包也不发布，避免部分恢复。"""
        first, target = self.create_package("first")
        second, other = self.create_package("second")
        second["integrity"] = "sha512-invalid"
        with self.assertRaisesRegex(ValueError, "摘要不一致"):
            self.run_restore([first, second])
        self.assertFalse((target / "lib/index.d.ts").exists())
        self.assertFalse((other / "lib/index.d.ts").exists())

    def test_version_and_archive_path_mismatch_are_rejected(self):
        """无参数；包名版本与本地不一致、物料文件名越界均在写入前失败。"""
        row, target = self.create_package()
        with self.assertRaisesRegex(ValueError, "版本不一致"):
            self.run_restore([{**row, "version": "2.0.0"}])
        with self.assertRaisesRegex(ValueError, "文件名越界"):
            self.run_restore([{**row, "filename": "../fixture.tgz"}])
        self.assertFalse((target / "lib/index.d.ts").exists())
