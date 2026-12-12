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

    PATHS = ("runtimeDir", "keyPath", "tlsCaFile")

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
