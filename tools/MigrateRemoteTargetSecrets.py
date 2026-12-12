"""功能：把 SSH 目标凭据从旧共享密钥迁入终端与中继服务私有目录。
实现：预览目标别名，应用时核对冲突、备份两端、原子写入并清理旧字段。
注册参数：--root 为终端配置根（设置 maintenanceRoot 时传该目录），默认主仓；--apply 才执行迁移。
"""
import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kernel.storage.AtomicJson import AtomicJson


class RemoteTargetSecretMigration:
    """离线迁移终端 SSH 凭据，不在报告中显示密钥正文。"""

    def __init__(self, root):
        """root 为项目根；固定旧共享配置与新终端私有目录。"""
        self.root = Path(root).resolve()
        self.old = self.root / "config" / "secrets.json"
        self.target = self.root / "config" / "terminal" / "RemoteSecrets.json"

    @staticmethod
    def _read(path):
        """path 为 JSON 文件；不存在时返回空对象，损坏显式失败。"""
        if not path.is_file():
            return {}
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError("远程凭据配置必须是 JSON 对象")
        return value

    def _plan(self):
        """无参数；比较旧新别名，冲突时拒绝覆盖。"""
        old = self._read(self.old)
        target = self._read(self.target)
        source = (old.get("remoteControl") or {}).get("targets") or {}
        existing = target.get("targets") or {}
        if not isinstance(source, dict) or not isinstance(existing, dict):
            raise ValueError("远程目标凭据必须是对象")
        for name, secret in source.items():
            if not isinstance(secret, dict) or (name in existing and existing[name] != secret):
                raise ValueError("远程目标凭据与终端私有配置冲突")
        return old, target, source

    def preview(self):
        """无参数；只报告待迁目标别名，不输出用户名、地址或密钥。"""
        _, _, source = self._plan()
        return {"ready": bool(source), "targets": sorted(source), "target": str(self.target)}

    def apply(self):
        """无参数；停服后备份并迁移，确认私有文件写入后移除旧字段。"""
        old, target, source = self._plan()
        if not source:
            raise ValueError("没有可迁移的 SSH 目标凭据")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        backup = self.root / "备份" / ("RemoteTargetSecretsv1.0-" + stamp)
        backup.mkdir(parents=True, exist_ok=False)
        original = {}
        for path, name in ((self.old, "旧共享密钥.json"), (self.target, "终端私有密钥.json")):
            original[path] = path.read_bytes() if path.is_file() else None
            if original[path] is not None:
                shutil.copy2(path, backup / name)
        (backup / "备份记录.json").write_text(json.dumps({
            "version": "1.0", "source": str(self.old), "target": str(self.target),
            "targets": sorted(source)}, ensure_ascii=False, indent=2), encoding="utf-8")
        (backup / "版本说明.md").write_text(
            "# 终端 SSH 凭据迁移备份 v1.0\n\n包含私密配置原件，恢复前先停止终端服务。\n",
            encoding="utf-8")
        try:
            self.target.parent.mkdir(parents=True, exist_ok=True)
            merged = {**target, "targets": {**(target.get("targets") or {}), **source}}
            AtomicJson.write(self.target, merged)
            if self._read(self.target).get("targets") != merged["targets"]:
                raise RuntimeError("终端私有凭据回读失败")
            old["remoteControl"].pop("targets", None)
            if not old["remoteControl"]:
                old.pop("remoteControl")
            AtomicJson.write(self.old, old)
        except Exception:
            for path, body in original.items():
                if body is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(body)
            raise
        return {"migrated": True, "targets": sorted(source), "backup": str(backup)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线迁移终端 SSH 目标凭据")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    migration = RemoteTargetSecretMigration(args.root)
    print(json.dumps(migration.apply() if args.apply else migration.preview(), ensure_ascii=False))
