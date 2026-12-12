"""功能：将新闻旧配置中的 QQ 投递目标迁入 Channels 私有目标文件。
实现：比对已有目标，原子写入新文件；备份旧文件后清除旧收件人字段。
注册参数：root 为个人代理根；默认只操作显式调用 migrate 的本地配置。
"""

import argparse
import json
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
        """无参数；校验目标、备份旧文件，并删除插件配置中的目标副本。"""
        old = self._read(self.old_path)
        push = old.get("push") or {}
        if not isinstance(push, dict):
            raise ValueError("新闻推送配置必须为对象")
        fields = {key: push[key] for key in ("userOpenid", "allowWakeupFallback") if key in push}
        if not fields:
            return {"ok": True, "migrated": False}
        target = ChannelTargetConfig._fields(push)
        new = self._read(self.new_path)
        current = ChannelTargetConfig._fields(new.get("qq"))
        if "qq" in new and not current:
            raise ValueError("Channels QQ 收件人配置无效，未清理旧文件")
        if target and current and current != target:
            raise ValueError("Channels 与新闻的 QQ 收件人配置冲突，未清理旧文件")
        if target and not current:
            self.new_path.parent.mkdir(parents=True, exist_ok=True)
            AtomicJson.write(self.new_path, {**new, "qq": target})
        if target:
            verified = ChannelTargetConfig(self.root, allow_legacy=False).read("qq")
            if verified != target:
                raise RuntimeError("Channels 目标写入校验失败，未清理旧文件")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        backup = self.root / "备份" / ("ChannelTargetMigrationv1.0-" + stamp)
        backup.mkdir(parents=True, exist_ok=False)
        copy = backup / "newsDigest.json"
        shutil.copy2(self.old_path, copy)
        record = {"version": "1.0", "source": str(self.old_path),
                  "backup": copy.name, "createdAt": stamp}
        (backup / "备份记录.json").write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                                encoding="utf-8")
        (backup / "版本说明.md").write_text(
            "# 通道投递目标迁移备份 v1.0\n\n保存迁移前的新闻配置；按备份记录恢复。\n",
            encoding="utf-8")
        try:
            old["push"] = {key: value for key, value in push.items() if key not in fields}
            AtomicJson.write(self.old_path, old)
        except Exception:
            shutil.copy2(copy, self.old_path)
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
