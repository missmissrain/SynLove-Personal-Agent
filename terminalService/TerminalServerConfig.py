"""功能：终端与中继服务独占读取服务器私有配置。
实现：只读取主仓 config/terminal/ServerConfig.json；显式迁移旧终端仓库配置并备份。
注册参数：root 为主仓根，component 为旧终端仓库根；相对资产路径按旧仓库根转换。
"""

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from kernel.storage.AtomicJson import AtomicJson


class TerminalServerConfig:
    """服务器配置的唯一磁盘归属与旧文件迁移入口。"""

    PATHS = ("runtimeDir", "keyPath", "tlsCaFile", "ffplay", "outboundNodeEntry", "outboundNodeConfig")

    def __init__(self, root, component=None):
        """root 为主仓根；component 为原 terminal-pc 仓库，可仅在迁移时提供。"""
        self.root = Path(root).resolve()
        self.component = Path(component).resolve() if component is not None else None
        self.path = self.root / "config/terminal/ServerConfig.json"

    def read(self):
        """无参数；读取主仓私有配置，校验格式并展开相对资产路径。"""
        value = json.loads(self.path.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError("服务器终端配置必须为 JSON 对象")
        for key in self.PATHS:
            raw = value.get(key)
            if isinstance(raw, str) and raw and not Path(raw).is_absolute():
                value[key] = str((self.root / raw).resolve())
        return value

    def migrate(self):
        """无参数；备份旧配置后迁入主仓，逐字段核对并删除旧配置副本。"""
        if self.component is None:
            raise ValueError("迁移旧配置须指定终端仓库根")
        old = self.component / "config/ServerConfig.json"
        if not old.is_file():
            raise FileNotFoundError("终端仓库旧服务器配置不存在")
        value = json.loads(old.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError("旧服务器终端配置必须为 JSON 对象")
        for key in self.PATHS:
            raw = value.get(key)
            if isinstance(raw, str) and raw and not Path(raw).is_absolute():
                value[key] = str((self.component / raw).resolve())
        exists = self.path.is_file()
        if exists:
            if self.read() != value:
                raise ValueError("新旧服务器终端配置冲突，未清理旧文件")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        backup = self.root / "备份" / ("TerminalServerConfigv1.0-" + stamp)
        backup.mkdir(parents=True, exist_ok=False)
        shutil.copy2(old, backup / "ServerConfig.json")
        record = {"version": "1.0", "source": str(old), "target": str(self.path),
                  "backup": "ServerConfig.json", "createdAt": stamp}
        (backup / "备份记录.json").write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
        (backup / "版本说明.md").write_text(
            "# 服务器终端配置迁移备份 v1.0\n\n保留迁移前私有配置，按备份记录可恢复。\n",
            encoding="utf-8")
        if not exists:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            AtomicJson.write(self.path, value)
            if self.read() != value:
                raise RuntimeError("服务器终端配置迁入校验失败")
        old.unlink()
        return {"ok": True, "backup": str(backup), "target": str(self.path)}

    def migrate_local_media(self):
        """无参数；将旧设备侧播放器路径和音量一次性复制到终端服务私有配置。"""
        if self.component is None:
            raise ValueError("迁移本机媒体配置须指定旧终端仓库根")
        old = self.component / "config/TerminalConfig.json"
        if not old.is_file():
            raise FileNotFoundError("旧设备侧媒体配置不存在")
        source = json.loads(old.read_text(encoding="utf-8-sig"))
        if not isinstance(source, dict):
            raise ValueError("旧设备侧配置必须为 JSON 对象")
        current = json.loads(self.path.read_text(encoding="utf-8-sig"))
        if not isinstance(current, dict):
            raise ValueError("服务器终端配置必须为 JSON 对象")
        normalized = self.read()
        changes = {}
        for key in ("ffplay", "volume"):
            if key not in source:
                continue
            value = source[key]
            if key == "ffplay" and isinstance(value, str) and value and not Path(value).is_absolute():
                value = str((self.component / value).resolve())
            if key in current and normalized[key] != value:
                raise ValueError("服务器与设备侧媒体配置冲突：" + key)
            if key not in current:
                changes[key] = value
        if not changes:
            return {"ok": True, "changed": False, "target": str(self.path)}
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        backup = self.root / "备份" / ("TerminalLocalMediav1.0-" + stamp)
        backup.mkdir(parents=True, exist_ok=False)
        shutil.copy2(self.path, backup / self.path.name)
        shutil.copy2(old, backup / old.name)
        record = {"version": "1.0", "source": str(old), "target": str(self.path),
                  "fields": sorted(changes), "createdAt": stamp}
        (backup / "备份记录.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        (backup / "版本说明.md").write_text("# 终端本机媒体配置迁移备份 v1.0\n", encoding="utf-8")
        AtomicJson.write(self.path, {**current, **changes})
        if any(self.read().get(key) != value for key, value in changes.items()):
            raise RuntimeError("终端本机媒体配置迁移校验失败")
        return {"ok": True, "changed": True, "backup": str(backup), "target": str(self.path)}

    def configure_outbound_node(self, entry, config):
        """entry 为 Node 启动脚本、config 为私有节点配置；备份后登记到终端服务，拒绝冲突。"""
        node_entry = Path(entry).resolve()
        node_config = Path(config).resolve()
        if not node_entry.is_file() or not node_config.is_file():
            raise FileNotFoundError("业务出站节点入口或私有配置不存在")
        current = json.loads(self.path.read_text(encoding="utf-8-sig"))
        if not isinstance(current, dict):
            raise ValueError("服务器终端配置必须为 JSON 对象")
        values = {"outboundNodeEntry": str(node_entry), "outboundNodeConfig": str(node_config)}
        for key, value in values.items():
            existing = self.read().get(key)
            if existing and existing != value:
                raise ValueError("服务器业务节点配置冲突：" + key)
        if all(self.read().get(key) == value for key, value in values.items()):
            return {"ok": True, "changed": False, "target": str(self.path)}
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        backup = self.root / "备份" / ("OutboundNodeConfigv1.0-" + stamp)
        backup.mkdir(parents=True, exist_ok=False)
        shutil.copy2(self.path, backup / self.path.name)
        (backup / "备份记录.json").write_text(json.dumps(
            {"version": "1.0", "target": str(self.path), "createdAt": stamp},
            ensure_ascii=False, indent=2), encoding="utf-8")
        (backup / "版本说明.md").write_text("# 业务出站节点终端归属配置备份 v1.0\n", encoding="utf-8")
        AtomicJson.write(self.path, {**current, **values})
        if any(self.read().get(key) != value for key, value in values.items()):
            raise RuntimeError("业务出站节点配置迁移校验失败")
        return {"ok": True, "changed": True, "backup": str(backup), "target": str(self.path)}
