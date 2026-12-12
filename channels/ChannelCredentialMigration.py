"""功能：将微信与 QQ 的历史共享凭据显式迁入 Channels 私有文件。
实现：先核对新旧来源并备份全部修改目标，再原子写入和清理旧字段；失败恢复原字节。
注册参数：root 为项目根，config_dir 为旧模型配置目录；CLI 需显式提供两者及 --apply。
"""

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from channels.QqCredentials import QqCredentials
from channels.WeixinCredentials import WeixinCredentials
from kernel.registry.ProjectPaths import model_config_dir
from kernel.storage.AtomicJson import AtomicJson


class ChannelCredentialMigration:
    """唯一获准读取旧共享凭据的离线迁移器。"""

    def __init__(self, root, config_dir=None):
        """root 为项目根；config_dir 为旧模型目录，缺省由统一路径定位。"""
        self.root = Path(root)
        self.old_dir = Path(config_dir) if config_dir else model_config_dir(self.root)
        self.weixin = WeixinCredentials(self.root)
        self.qq = QqCredentials(self.root)

    def _read(self, path):
        """path 为 JSON 文件；缺失返回空对象，损坏或非对象明确拒绝迁移。"""
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {}
        if not isinstance(value, dict):
            raise ValueError("通道凭据文件必须为 JSON 对象")
        return value

    def migrate(self):
        """无参数；对比所有历史来源，备份后归并到 Channels 并清除旧字段。"""
        old_config_path = self.old_dir / "modelConfig.json"
        old_config = self._read(old_config_path)
        secret_paths = list(dict.fromkeys((self.old_dir / "secrets.json", self.root / "config/secrets.json")))
        qq_paths = list(dict.fromkeys((self.old_dir / "qqCredentials.json", self.root / "config/qqCredentials.json")))
        secrets = {path: self._read(path) for path in secret_paths}
        qq_files = {path: self._read(path) for path in qq_paths}

        old_weixin = {}
        for source in (old_config.get("weixin"), *(item.get("weixin") for item in secrets.values())):
            if source is None:
                continue
            if not isinstance(source, dict):
                raise ValueError("微信历史凭据必须为对象")
            for key, value in source.items():
                if key in old_weixin and old_weixin[key] and value and old_weixin[key] != value:
                    raise ValueError("微信历史凭据互相冲突：" + key)
                if value:
                    old_weixin[key] = value
        private_weixin = self.weixin.bootstrap()
        for key, value in old_weixin.items():
            if private_weixin.get(key) and private_weixin[key] != value:
                raise ValueError("微信新旧凭据冲突，未清理旧文件：" + key)
        final_weixin = {**old_weixin, **private_weixin}
        if old_weixin and not (final_weixin.get("token") and final_weixin.get("botId")):
            raise ValueError("微信历史凭据缺少 token 或 botId，未清理旧文件")

        old_qq = {}
        qq_sources = [old_config.get("qq"), *(item.get("qq") for item in secrets.values()),
                      *(item or None for item in qq_files.values())]
        for source in qq_sources:
            if source is None:
                continue
            fields = QqCredentials._fields(source)
            if old_qq and old_qq != fields:
                raise ValueError("QQ 新旧凭据冲突，未清理旧文件")
            old_qq = fields
        private_qq = self.qq.read()
        if old_qq and private_qq and old_qq != private_qq:
            raise ValueError("QQ 新旧凭据冲突，未清理旧文件")

        retired = {}
        if any(key in old_config for key in ("weixin", "qq")):
            retired[old_config_path] = {key: value for key, value in old_config.items()
                                        if key not in ("weixin", "qq")}
        for path, value in secrets.items():
            keys = ("weixin", "qq")
            if any(key in value for key in keys):
                retired[path] = {key: item for key, item in value.items() if key not in keys}
        for path, value in qq_files.items():
            if value and path.is_file():
                retired[path] = None
        write_weixin = bool(old_weixin) and (private_weixin != final_weixin
            or not self.weixin.config_path.is_file() or not self.weixin.secret_path.is_file())
        write_qq = bool(old_qq) and not self.qq.path.is_file()
        if not retired and not write_weixin and not write_qq:
            return {"ok": True, "migrated": False, "retiredFiles": 0}

        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        backup = self.root / "备份" / ("ChannelCredentialMigrationv1.0-" + stamp)
        backup.mkdir(parents=True, exist_ok=False)
        targets = list(retired)
        if write_weixin:
            targets.extend((self.weixin.config_path, self.weixin.secret_path))
        if write_qq:
            targets.append(self.qq.path)
        copies = {}
        for index, path in enumerate(dict.fromkeys(targets)):
            copy = backup / (str(index) + "-" + path.name) if path.is_file() else None
            if copy:
                shutil.copy2(path, copy)
            copies[path] = copy
        record = {"version": "1.0", "createdAt": stamp,
                  "files": [{"source": str(path), "backup": copy.name if copy else None}
                            for path, copy in copies.items()]}
        (backup / "备份记录.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        (backup / "版本说明.md").write_text(
            "# 通道凭据迁移备份 v1.0\n\n按备份记录恢复；backup 为空表示原文件不存在。\n", encoding="utf-8")
        try:
            if write_weixin:
                config = self._read(self.weixin.config_path)
                secret = self._read(self.weixin.secret_path)
                config["weixin"] = {key: value for key, value in final_weixin.items() if key != "token"}
                secret["weixin"] = {"token": final_weixin["token"]}
                self.weixin.config_path.parent.mkdir(parents=True, exist_ok=True)
                AtomicJson.write(self.weixin.config_path, config)
                AtomicJson.write(self.weixin.secret_path, secret)
                if self.weixin.bootstrap() != final_weixin:
                    raise RuntimeError("微信私有凭据回读校验失败")
            if write_qq:
                self.qq.save(old_qq)
                if self.qq.read() != old_qq:
                    raise RuntimeError("QQ 私有凭据回读校验失败")
            for path, value in retired.items():
                if value is None:
                    path.unlink()
                else:
                    AtomicJson.write(path, value)
        except BaseException:
            for path, copy in copies.items():
                if copy is None:
                    path.unlink(missing_ok=True)
                else:
                    shutil.copy2(copy, path)
            raise
        return {"ok": True, "migrated": True, "retiredFiles": len(retired), "backup": str(backup)}


def main():
    """无参数；要求旧目录及 --apply，执行后只打印脱敏结果。"""
    parser = argparse.ArgumentParser(description="迁移 SynLove 通道凭据")
    parser.add_argument("--root", required=True, help="个人智能体工程根目录")
    parser.add_argument("--config-dir", required=True, help="待迁移的共享配置目录")
    parser.add_argument("--apply", action="store_true", help="确认执行写入与旧字段清理")
    args = parser.parse_args()
    if not args.apply:
        parser.error("执行迁移必须提供 --apply")
    print(json.dumps(ChannelCredentialMigration(args.root, args.config_dir).migrate(), ensure_ascii=False))


if __name__ == "__main__":
    main()
