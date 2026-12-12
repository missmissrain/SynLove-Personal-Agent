"""功能：补齐Harness依赖包丢失的真实上游类型声明。
实现：读取npm pack物料索引并核对SHA512及包名版本，只补缺失声明和许可证，不覆盖本地定制文件。
注册参数：--index为npm pack输出或config/HarnessTypePackages.json，--packages为下载目录。
"""
import argparse
import base64
import hashlib
import json
import tarfile
import time
from pathlib import Path, PurePosixPath


class RestoreHarnessTypes:
    """离线物料恢复器，不安装或执行第三方运行代码。"""

    def __init__(self, root):
        """root为开发根；所有写入必须落在其backend依赖包真实目录内。"""
        self.root = Path(root).resolve()
        self.backend = self.root / "backend"

    def read_package(self, row, packages):
        """row为npm索引条目，packages为归档目录；核验物料与本地精确版本并生成补件计划。"""
        filename = row["filename"]
        if Path(filename).name != filename:
            raise ValueError("物料文件名越界")
        archive = packages / filename
        raw = archive.read_bytes()
        actual = "sha512-" + base64.b64encode(hashlib.sha512(raw).digest()).decode("ascii")
        if row.get("integrity") != actual:
            raise ValueError("上游类型物料摘要不一致")
        target = (self.backend / "node_modules" / row["name"]).resolve()
        target.relative_to(self.backend)
        installed = json.loads((target / "package.json").read_text("utf-8-sig"))
        if installed.get("name") != row["name"] or installed.get("version") != row["version"]:
            raise ValueError("类型物料与本地包名或版本不一致")
        changes = []
        with tarfile.open(archive, "r:gz") as stream:
            declared = json.loads(stream.extractfile("package/package.json").read())
            if declared.get("name") != row["name"] or declared.get("version") != row["version"]:
                raise ValueError("归档清单与npm索引不一致")
            for member in stream.getmembers():
                path = PurePosixPath(member.name)
                if not member.isfile() or not path.parts or path.parts[0] != "package":
                    continue
                rel = PurePosixPath(*path.parts[1:])
                if (".." in rel.parts or not (str(rel).endswith((".d.ts", ".d.mts", ".d.cts"))
                        or rel.name.lower() in ("license", "license.txt", "license.md"))):
                    continue
                file = (target / str(rel)).resolve()
                file.relative_to(target)
                data = stream.extractfile(member).read()
                if file.exists():
                    # 已有声明可能包含本地扩展，保留并另行按源码生成，不用上游包覆盖。
                    continue
                changes.append((file, data))
        return changes

    def run_restore(self, index, packages):
        """index/packages为已下载索引与物料；全量核验成功后仅新增缺件并保存可回滚记录。"""
        rows = json.loads(Path(index).read_text("utf-8-sig"))
        if isinstance(rows, dict):
            if type(rows.get("version")) is not int or rows["version"] != 1:
                raise ValueError("类型物料清单版本无效")
            rows = rows.get("packages")
        if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
            raise ValueError("类型物料清单必须包含包条目")
        packages = Path(packages).resolve()
        plans = []
        for row in rows:
            plans.extend(self.read_package(row, packages))
        backup = self.root / "备份" / ("HarnessUpstreamTypesv1.0-" + str(time.time_ns()))
        backup.mkdir(parents=True)
        record = {"version": "1.0", "added": [file.relative_to(self.root).as_posix() for file, _ in plans],
                  "packages": [{key: row[key] for key in ("name", "version", "integrity")} for row in rows]}
        (backup / "版本记录.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), "utf-8")
        (backup / "说明.md").write_text("只新增记录中的缺失上游声明和许可证；未覆盖任何既有源码、声明或运行JS。\n", "utf-8")
        for file, data in plans:
            file.parent.mkdir(parents=True, exist_ok=True)
            with file.open("xb") as writer:
                writer.write(data)
        return {"ok": True, "packages": len(rows), "restored": len(plans)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线补齐精确版本的Harness类型物料")
    parser.add_argument("--index", required=True)
    parser.add_argument("--packages", required=True)
    args = parser.parse_args()
    print(json.dumps(RestoreHarnessTypes(Path(__file__).resolve().parents[1]).run_restore(args.index, args.packages)))
