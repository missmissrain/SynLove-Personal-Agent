"""功能：显式清理Core旧通道凭据引用并登记环境清退策略，可按原字节回滚。
实现：默认预览；显式列出旧自定义ref，备份两目标后原子发布；后续文件变更时拒绝回滚覆盖。
注册参数：--root为Core根、--credentials为Core凭据、--ref可重复、--apply才写入。
"""
import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from coreService.CoreCredentialPolicy import CoreCredentialPolicy
from kernel.storage.AtomicJson import AtomicJson


class RetireCoreChannelCredentials:
    """离线维护Core所有的旧ref，不接触Channels或Models凭据仓储。"""

    def __init__(self, root, credentials):
        """root/credentials为显式Core目标；凭据路径不能由通道元数据代替指定。"""
        self.root = Path(root).resolve()
        self.credentials = Path(credentials).resolve()
        self.policy = CoreCredentialPolicy(self.root)

    def migrate(self, refs, apply=False):
        """refs为明确的旧通道名称，apply控制实际写入；返回不含凭据正文的变更计数。"""
        retired = self.policy.validate_refs(list(dict.fromkeys([
            *self.policy.retired_refs(), *self.policy.validate_refs(refs)])))
        original = self.credentials.read_bytes() if self.credentials.is_file() else None
        document = yaml.safe_load(original.decode("utf-8-sig")) if original is not None else {}
        if not isinstance(document, dict) or not isinstance(document.get("refs", {}), dict):
            raise ValueError("Core凭据文件结构无效")
        remaining = document.get("refs", {})
        count = sum(ref in remaining for ref in retired)
        document["refs"] = {name: value for name, value in remaining.items() if name not in retired}
        report = {"ok": True, "applied": False, "retiredRefs": len(retired), "removedRefs": count}
        if not apply:
            return report
        values = {self.policy.path: json.dumps({"version": 1, "refs": retired}, ensure_ascii=False,
                                               indent=2).encode("utf-8")}
        if original is not None:
            values[self.credentials] = yaml.safe_dump(document, allow_unicode=True, sort_keys=False).encode("utf-8")
        if (self.credentials.read_bytes() if self.credentials.is_file() else None) != original:
            raise RuntimeError("Core凭据在预览期间发生变化，拒绝覆盖")
        backup = self.root / "备份" / ("CoreChannelCredentialsv1.0-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f"))
        backup.mkdir(parents=True)
        rows = []
        for index, (path, data) in enumerate(values.items()):
            old = path.read_bytes() if path.is_file() else None
            if old is not None:
                (backup / str(index)).write_bytes(old)
            rows.append({"path": str(path), "old": old is not None,
                         "before": hashlib.sha256(old).hexdigest() if old is not None else None,
                         "after": hashlib.sha256(data).hexdigest(), "file": str(index)})
        AtomicJson.write(backup / "版本记录.json", {"version": 1, "rows": rows})
        (backup / "说明.md").write_text("Core通道引用迁移原字节备份，含私有凭据，不得提交。\n", encoding="utf-8")
        try:
            for path, data in values.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                AtomicJson.write_bytes(path, data)
        except Exception:
            self._restore_rows(backup, rows)
            raise
        return {**report, "applied": True, "backup": str(backup)}

    @staticmethod
    def _restore_rows(backup, rows):
        """backup/rows为本次私有备份；先校验全部原始字节，再恢复存在或缺失状态。"""
        restored = []
        for row in rows:
            data = (backup / row["file"]).read_bytes() if row["old"] else None
            if data is not None and hashlib.sha256(data).hexdigest() != row["before"]:
                raise ValueError("Core迁移原件摘要不符")
            restored.append((Path(row["path"]), data))
        for path, data in restored:
            if data is None:
                path.unlink(missing_ok=True)
            else:
                AtomicJson.write_bytes(path, data)

    def restore(self, backup):
        """backup为该工具的私有备份目录；仅在目标仍是本次迁移结果时恢复。"""
        folder = Path(backup).resolve()
        value = json.loads((folder / "版本记录.json").read_text(encoding="utf-8"))
        if value.get("version") != 1 or not isinstance(value.get("rows"), list):
            raise ValueError("Core迁移备份结构无效")
        rows = value["rows"]
        allowed = {self.credentials, self.policy.path.resolve()}
        if not rows or any(Path(row["path"]).resolve() not in allowed or not str(row["file"]).isdigit() for row in rows):
            raise ValueError("Core迁移备份目标无效")
        for row in rows:
            path = Path(row["path"])
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != row["after"]:
                raise RuntimeError("Core配置已有后续变更，拒绝覆盖")
        self._restore_rows(folder, rows)
        return {"ok": True, "restored": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="显式退役Core旧通道引用；默认只预览")
    parser.add_argument("--root", required=True)
    parser.add_argument("--credentials", required=True)
    parser.add_argument("--ref", action="append", default=[])
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--restore")
    args = parser.parse_args()
    tool = RetireCoreChannelCredentials(args.root, args.credentials)
    print(json.dumps(tool.restore(args.restore) if args.restore else tool.migrate(args.ref, args.apply), ensure_ascii=False))
