"""功能：将旧设备数据库物理拆分为清单库和指令库。

实现：只读打开旧 devices.sqlite，复制 devices/pairs/messages/nonces 到清单库，
复制 commands 到独立指令库，逐表校验行数、主键集合和内容哈希。源库不修改，
输出使用临时文件原子替换，并生成可审计 manifest；显式安装在终端服务锁下备份和切换。
注册参数：source_path 为旧数据库；output_dir 为拆分输出目录；overwrite 默认 False；安装需提供服务根与运行目录。
"""

import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from kernel.process.ServiceLease import ServiceLease
from kernel.storage.SqlDatabase import SqlDatabase


class DeviceDatabaseMigration:
    """设备库拆分迁移器，迁移期间不接管线上写入。"""

    INVENTORY_TABLES = ("devices", "pairs", "messages", "nonces")
    COMMAND_TABLES = ("commands",)

    def __init__(self, source_path, output_dir, overwrite=False):
        """source_path 为旧库；output_dir 为输出目录；overwrite 控制是否覆盖已有产物。"""
        self.source = Path(source_path).resolve()
        self.output = Path(output_dir).resolve()
        self.overwrite = bool(overwrite)

    def migrate(self):
        """无参数；执行拆分、校验并返回 manifest，源库始终保持不变。"""
        if not self.source.is_file():
            raise FileNotFoundError(str(self.source))
        self.output.mkdir(parents=True, exist_ok=True)
        inventory = self.output / "devices-inventory.sqlite"
        commands = self.output / "devices-commands.sqlite"
        manifest_path = self.output / "device-database-migration.json"
        outputs = (inventory, commands, manifest_path)
        if any(path.exists() and path.samefile(self.source) for path in outputs):
            raise ValueError("拆分产物不能覆盖源库")
        if not self.overwrite and any(path.exists() for path in outputs):
            raise FileExistsError("拆分产物已存在")
        with tempfile.TemporaryDirectory(dir=self.output) as temp:
            temp_dir = Path(temp)
            inv_tmp, cmd_tmp = temp_dir / inventory.name, temp_dir / commands.name
            source_hash = self._file_hash(self.source)
            with SqlDatabase(self.source, read_only=True).snapshot() as observer:
                version = observer.execute("PRAGMA data_version").fetchone()[0]
                with SqlDatabase(self.source, read_only=True).snapshot() as source:
                    source.execute("BEGIN")
                    for target, tables in ((inv_tmp, self.INVENTORY_TABLES), (cmd_tmp, self.COMMAND_TABLES)):
                        with SqlDatabase(target).session() as dest:
                            self._copy_tables(source, dest, tables)
                    checks = self._checks(source, inv_tmp, cmd_tmp)
                if (observer.execute("PRAGMA data_version").fetchone()[0] != version
                        or self._file_hash(self.source) != source_hash):
                    raise RuntimeError("源库在迁移期间发生变化")
            manifest = {"source": str(self.source), "sourceSha256": source_hash,
                        "inventory": str(inventory), "commands": str(commands),
                        "checks": checks, "sourceUnchanged": True}
            staged_manifest = temp_dir / manifest_path.name
            staged_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            self._publish(((inv_tmp, inventory), (cmd_tmp, commands),
                           (staged_manifest, manifest_path)), temp_dir)
            return manifest

    def _publish(self, files, temp_dir, verify=None):
        """files 为暂存文件和目标，temp_dir 为回滚目录，verify 为发布后校验回调；失败恢复整组。"""
        previous = {}
        for _, final in files:
            if final.exists():
                backup = temp_dir / (final.name + ".previous")
                shutil.copy2(final, backup)
                previous[final] = backup
        published = []
        try:
            for staged, final in files:
                os.replace(staged, final)
                published.append(final)
            if verify is not None:
                verify()
        except BaseException:
            for final in reversed(published):
                if final in previous:
                    os.replace(previous[final], final)
                else:
                    final.unlink(missing_ok=True)
            raise

    def install(self, manifest_path, service_root, runtime_dir):
        """manifest_path 为拆分清单，service_root 为终端服务根，runtime_dir 为配置的数据目录；停服锁下显式切换。"""
        root = Path(service_root).resolve()
        runtime = Path(runtime_dir).resolve()
        inventory = runtime / "devices.sqlite"
        commands = runtime / "devices-commands.sqlite"
        marker = runtime / "device-database-cutover.json"
        manifest_file = Path(manifest_path).resolve()
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        split_inventory = Path(manifest["inventory"]).resolve()
        split_commands = Path(manifest["commands"]).resolve()
        if (inventory != self.source or Path(manifest["source"]).resolve() != inventory
                or split_inventory == inventory or split_commands == commands):
            raise ValueError("拆分清单与终端运行目录不匹配")
        with_lease = ServiceLease(root / "runtime/terminalService/service.lock").acquire()
        try:
            if marker.exists():
                raise RuntimeError("已有未完成的设备数据库切换；请先恢复")
            if any(path.exists() for path in (commands, commands.with_name(commands.name + "-wal"),
                                               commands.with_name(commands.name + "-journal"))):
                raise FileExistsError("运行目录已有指令库或日志，拒绝覆盖可能新增的指令")
            if not inventory.is_file() or any(path.exists() for path in (
                    inventory.with_name(inventory.name + "-wal"),
                    inventory.with_name(inventory.name + "-journal"))):
                raise RuntimeError("原清单库缺失或仍有事务日志；请停服并完成检查点")
            self._verify_manifest(manifest, split_inventory, split_commands)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
            backup = root / "备份" / ("DeviceDatabaseCutoverv1.0-" + stamp)
            backup.mkdir(parents=True, exist_ok=False)
            old = backup / inventory.name
            with SqlDatabase(inventory, read_only=True).snapshot() as source:
                with SqlDatabase(old).session() as dest:
                    source.backup(dest)
            with SqlDatabase(old, read_only=True).snapshot() as source:
                self._check_source(source, manifest)
            shutil.copy2(manifest_file, backup / manifest_file.name)
            record = {"version": "1.0", "source": str(inventory), "commands": str(commands),
                      "backup": str(old), "manifest": str(backup / manifest_file.name), "createdAt": stamp}
            (backup / "备份记录.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            with tempfile.TemporaryDirectory(dir=runtime) as temp:
                staged = Path(temp)
                inv_tmp, cmd_tmp = staged / inventory.name, staged / commands.name
                shutil.copy2(split_inventory, inv_tmp)
                shutil.copy2(split_commands, cmd_tmp)
                marker_tmp = staged / marker.name
                marker_tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(marker_tmp, marker)

                def verify():
                    """无参数；验证运行目录中的两库与拆分清单逐表一致。"""
                    self._verify_manifest(manifest, inventory, commands)

                self._publish(((inv_tmp, inventory), (cmd_tmp, commands)), staged, verify)
            marker.unlink()
            return {"ok": True, "backup": str(backup), "inventory": str(inventory),
                    "commands": str(commands), "checks": manifest["checks"]}
        finally:
            with_lease.close()

    def recover_cutover(self, service_root, runtime_dir):
        """service_root 为服务根，runtime_dir 为运行目录；停服锁下从切换备份恢复旧库。"""
        root = Path(service_root).resolve()
        runtime = Path(runtime_dir).resolve()
        inventory = runtime / "devices.sqlite"
        commands = runtime / "devices-commands.sqlite"
        marker = runtime / "device-database-cutover.json"
        lease = ServiceLease(root / "runtime/terminalService/service.lock").acquire()
        try:
            if any(path.exists() for path in (
                    inventory.with_name(inventory.name + "-wal"),
                    commands.with_name(commands.name + "-wal"),
                    inventory.with_name(inventory.name + "-journal"),
                    commands.with_name(commands.name + "-journal"))):
                raise RuntimeError("运行目录仍有事务日志；拒绝覆盖未检查点的数据")
            record = json.loads(marker.read_text(encoding="utf-8"))
            if Path(record["source"]).resolve() != inventory or Path(record["commands"]).resolve() != commands:
                raise ValueError("切换标记与运行目录不匹配")
            backup = Path(record["backup"]).resolve()
            if not backup.is_file() or root not in backup.parents:
                raise ValueError("切换备份不存在或不属于服务根")
            manifest = json.loads(Path(record["manifest"]).read_text(encoding="utf-8"))
            with SqlDatabase(backup, read_only=True).snapshot() as source:
                self._check_source(source, manifest)
            if inventory.exists():
                with SqlDatabase(inventory, read_only=True).snapshot() as db:
                    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    if "commands" in tables:
                        self._check_source(db, manifest)
                    else:
                        for table in self.INVENTORY_TABLES:
                            count, digest = self._table_digest(db, table)
                            expected = manifest["checks"][table]
                            if (count, digest) != (expected["sourceRows"], expected["sourceHash"]):
                                raise RuntimeError("清单库可能有新写入；拒绝恢复")
            if commands.exists():
                with SqlDatabase(commands, read_only=True).snapshot() as db:
                    count, digest = self._table_digest(db, "commands")
                    expected = manifest["checks"]["commands"]
                    if (count, digest) != (expected["sourceRows"], expected["sourceHash"]):
                        raise RuntimeError("指令库可能有新写入；拒绝恢复")
            with tempfile.TemporaryDirectory(dir=runtime) as temp:
                staged = Path(temp) / inventory.name
                shutil.copy2(backup, staged)
                os.replace(staged, inventory)
            commands.unlink(missing_ok=True)
            marker.unlink()
            return {"ok": True, "inventory": str(inventory), "backup": str(backup)}
        finally:
            lease.close()

    def _verify_manifest(self, manifest, inventory, commands):
        """manifest 为拆分清单，inventory/commands 为两库路径；逐表核对行数和哈希。"""
        for path, tables in ((inventory, self.INVENTORY_TABLES), (commands, self.COMMAND_TABLES)):
            with SqlDatabase(path, read_only=True).snapshot() as db:
                for table in tables:
                    count, digest = self._table_digest(db, table)
                    expected = manifest["checks"][table]
                    if (count, digest) != (expected["sourceRows"], expected["sourceHash"]):
                        raise ValueError("拆分产物校验失败：" + table)

    def _check_source(self, source, manifest):
        """source 为运行目录原数据库快照，manifest 为拆分清单；拒绝拆分后新写入。"""
        for table in self.INVENTORY_TABLES + self.COMMAND_TABLES:
            count, digest = self._table_digest(source, table)
            expected = manifest["checks"][table]
            if (count, digest) != (expected["sourceRows"], expected["sourceHash"]):
                raise RuntimeError("拆分后原数据库发生变化：" + table)

    def _copy_tables(self, source, dest, tables):
        """source/dest 为数据库连接，tables 为固定表名；按行复制结构和记录。"""
        for table in tables:
            schema = source.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            if not schema or not schema[0]:
                raise ValueError("源库缺少表：" + table)
            dest.execute(schema[0])
            rows = source.execute(f'SELECT * FROM "{table}" ORDER BY rowid')
            marks = ",".join("?" for _ in rows.description)
            dest.executemany(f'INSERT INTO "{table}" VALUES ({marks})', rows)

    def restore(self, manifest_path, target_path):
        """manifest_path 为迁移清单；target_path 为恢复旧库路径；按清单哈希验证后原子写入。"""
        manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        target = Path(target_path).resolve()
        if target.exists() and not self.overwrite:
            raise FileExistsError(str(target))
        inventory = Path(manifest["inventory"])
        commands = Path(manifest["commands"])
        inputs = (inventory, commands, Path(manifest["source"]), Path(manifest_path))
        if target.exists() and any(path.exists() and target.samefile(path) for path in inputs):
            raise ValueError("恢复目标不能覆盖源库或拆分产物")
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            tmp = Path(temp) / target.name
            with SqlDatabase(tmp).session() as dest:
                for source_path, tables in ((inventory, self.INVENTORY_TABLES),
                                            (commands, self.COMMAND_TABLES)):
                    with SqlDatabase(source_path, read_only=True).snapshot() as source:
                        self._copy_tables(source, dest, tables)
            with SqlDatabase(tmp, read_only=True).snapshot() as restored:
                for table in self.INVENTORY_TABLES + self.COMMAND_TABLES:
                    count, digest = self._table_digest(restored, table)
                    expected = manifest["checks"][table]
                    if (count, digest) != (expected["sourceRows"], expected["sourceHash"]):
                        raise ValueError("恢复表校验失败：" + table)
            os.replace(tmp, target)
        return {"target": str(target), "verified": True,
                "sha256": self._file_hash(target), "sourceSha256": manifest.get("sourceSha256")}

    def _checks(self, source, inventory, commands):
        """source/inventory/commands 为源库和两个临时拆分库；返回逐表校验结果。"""
        result = {}
        for target, tables in ((inventory, self.INVENTORY_TABLES), (commands, self.COMMAND_TABLES)):
            with SqlDatabase(target, read_only=True).snapshot() as db:
                for table in tables:
                    source_count, left = self._table_digest(source, table)
                    target_count, right = self._table_digest(db, table)
                    ok = (source_count, left) == (target_count, right)
                    result[table] = {"sourceRows": source_count, "targetRows": target_count,
                                     "sourceHash": left, "targetHash": right, "ok": ok}
                    if not ok:
                        raise ValueError("表校验失败：" + table)
        return result

    @staticmethod
    def _table_digest(db, table):
        """db 为数据库连接，table 为固定表名；逐行计算旧版 JSON 数组的摘要和行数。"""
        digest = hashlib.sha256(b"[")
        count = 0
        for count, row in enumerate(db.execute(f'SELECT * FROM "{table}" ORDER BY rowid'), 1):
            if count > 1:
                digest.update(b",")
            payload = json.dumps(list(row), ensure_ascii=False, default=str, separators=(",", ":"))
            digest.update(payload.encode("utf-8"))
        digest.update(b"]")
        return count, digest.hexdigest()

    @staticmethod
    def _file_hash(path):
        """path 为文件；分块计算 SHA-256。"""
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
