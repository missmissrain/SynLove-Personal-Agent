"""功能：将新闻旧配置或部署环境中的 QQ 投递目标迁入 Channels 私有目标文件。
实现：核对来源冲突，先备份再原子写入；失败时恢复旧文件和目标文件。
注册参数：root 为个人代理根；默认只操作显式调用 migrate 的本地配置。
"""

import argparse
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

from channels.ChannelTargetConfig import ChannelTargetConfig
from kernel.storage.AtomicJson import AtomicJson


class ChannelTargetMigration:
    """只搬迁投递目标，不修改新闻的启用状态和通道选择。"""

    def __init__(self, root):
        """root 为项目根；确定旧新闻配置、新通道配置及备份位置。"""
        self.root = Path(root)
        self.old_path = self.root / "newsDigest/config/newsDigest.json"
        self.new_path = self.root / "config/channelTargets.json"

    def _read(self, path):
        """path 为 JSON 配置；缺失返回空对象，损坏时拒绝迁移。"""
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {}
        if not isinstance(value, dict):
            raise ValueError("投递目标配置必须为 JSON 对象")
        return value

    def migrate(self):
        """无参数；校验旧文件和环境目标，备份后迁入唯一 Channels 配置。"""
        old = self._read(self.old_path)
        push = old.get("push") or {}
        if not isinstance(push, dict):
            raise ValueError("新闻推送配置必须为对象")
        fields = {key: push[key] for key in ("userOpenid", "allowWakeupFallback") if key in push}
        legacy = ChannelTargetConfig._fields(push)
        env_value = os.environ.get("QQ_OWNER_OPENID", "").strip()
        env_target = ChannelTargetConfig._fields({"userOpenid": env_value})
        if legacy and env_target and legacy["userOpenid"] != env_target["userOpenid"]:
            raise ValueError("新闻与环境的 QQ 收件人配置冲突，未迁移")
        target = legacy or env_target
        new = self._read(self.new_path)
        current = ChannelTargetConfig._fields(new.get("qq"))
        if "qq" in new and not current:
            raise ValueError("Channels QQ 收件人配置无效，未清理旧文件")
        if target and current and current["userOpenid"] != target["userOpenid"]:
            raise ValueError("Channels 与新闻的 QQ 收件人配置冲突，未清理旧文件")
        if legacy and current and current != legacy:
            raise ValueError("Channels 与新闻的 QQ 投递选项冲突，未清理旧文件")
        if not fields and (not target or current):
            return {"ok": True, "migrated": False}
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        backup = self.root / "备份" / ("ChannelTargetMigrationv1.0-" + stamp)
        backup.mkdir(parents=True, exist_ok=False)
        old_copy = backup / "newsDigest.json"
        new_copy = backup / "channelTargets.json"
        if fields:
            shutil.copy2(self.old_path, old_copy)
        if self.new_path.is_file():
            shutil.copy2(self.new_path, new_copy)
        record = {"version": "1.0", "source": str(self.old_path),
                  "backup": old_copy.name if fields else None,
                  "targetBackup": new_copy.name if new_copy.is_file() else None,
                  "createdAt": stamp}
        (backup / "备份记录.json").write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
        (backup / "版本说明.md").write_text(
            "# 通道投递目标迁移备份 v1.0\n\n保存修改前的配置文件；按备份记录恢复。\n",
            encoding="utf-8")
        try:
            if target and not current:
                self.new_path.parent.mkdir(parents=True, exist_ok=True)
                AtomicJson.write(self.new_path, {**new, "qq": target})
                verified = ChannelTargetConfig(self.root).read("qq")
                if verified != target:
                    raise RuntimeError("Channels 目标写入校验失败，未清理旧文件")
            if fields:
                old["push"] = {key: value for key, value in push.items() if key not in fields}
                AtomicJson.write(self.old_path, old)
        except BaseException:
            if old_copy.is_file():
                shutil.copy2(old_copy, self.old_path)
            if new_copy.is_file():
                shutil.copy2(new_copy, self.new_path)
            else:
                self.new_path.unlink(missing_ok=True)
            raise
        return {"ok": True, "migrated": True, "backup": str(backup)}


def main():
    """无参数；要求显式项目根和 apply 标志执行本地数据迁移。"""
    parser = argparse.ArgumentParser(description="迁移 SynLove 通道投递目标")
    parser.add_argument("--root", required=True, help="个人代理工程根")
    parser.add_argument("--apply", action="store_true", help="确认写入并清理旧字段")
    args = parser.parse_args()
    if not args.apply:
        parser.error("执行迁移必须提供 --apply")
    print(json.dumps(ChannelTargetMigration(args.root).migrate(), ensure_ascii=False))


if __name__ == "__main__":
    main()
