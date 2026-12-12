"""功能：显式搬迁 Electron 旧开屏轮换记录到 Facts 私有状态。
实现：先核验旧 JSON 和新旧冲突，备份原件后原子写入；旧文件留作回滚证据。
注册参数：--root 为项目根，--legacy 为旧 Electron 用户目录的 JSON，--apply 才执行。
"""
import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from facts.DesktopOpeningState import DesktopOpeningState
from kernel.storage.AtomicJson import AtomicJson


class MigrateDesktopOpeningState:
    """只在明确指定旧文件时执行一次桌面状态搬迁。"""

    def __init__(self, root, legacy):
        """root 为项目根；legacy 为原 Electron 用户数据文件路径。"""
        self.root = Path(root)
        self.legacy = Path(legacy)
        self.target = DesktopOpeningState(root).path

    def migrate(self):
        """无参数；核验并备份旧状态，目标存在时拒绝覆盖不同内容。"""
        value = json.loads(self.legacy.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict) or type(value.get("next")) is not int or not 0 <= value["next"] < 3:
            raise ValueError("旧开屏状态无效")
        for key in ("shownAt", "inactiveAt"):
            item = value.get(key)
            if item is not None and (type(item) not in (int, float) or item < 0):
                raise ValueError("旧开屏时间无效")
        state = {key: value.get(key) for key in ("next", "shownAt", "inactiveAt")}
        state["requestId"] = 0
        if self.target.exists():
            current = json.loads(self.target.read_text(encoding="utf-8-sig"))
            if current != state:
                raise ValueError("Facts 已有不同开屏状态，拒绝覆盖")
            return {"ok": True, "migrated": False}
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        backup = self.root / "备份" / ("DesktopOpeningStatev1.0-" + stamp)
        backup.mkdir(parents=True, exist_ok=False)
        shutil.copy2(self.legacy, backup / "OpeningPlaybackState.json")
        (backup / "备份记录.json").write_text(json.dumps({
            "version": "1.0", "source": str(self.legacy), "target": str(self.target),
            "createdAt": stamp}, ensure_ascii=False, indent=2), encoding="utf-8")
        (backup / "版本说明.md").write_text(
            "# 桌面开屏状态迁移备份 v1.0\n\n旧文件保持原位；删除新文件即可回滚。\n", encoding="utf-8")
        self.target.parent.mkdir(parents=True, exist_ok=True)
        try:
            AtomicJson.write(self.target, state)
        except BaseException:
            self.target.unlink(missing_ok=True)
            raise
        return {"ok": True, "migrated": True, "backup": str(backup)}


def main():
    """无参数；解析显式旧文件和应用开关，执行后只输出非敏感结果。"""
    parser = argparse.ArgumentParser(description="迁移桌面开屏轮换状态")
    parser.add_argument("--root", required=True, help="个人代理项目根")
    parser.add_argument("--legacy", required=True, help="Electron 用户目录的旧状态 JSON")
    parser.add_argument("--apply", action="store_true", help="确认写入 Facts 私有状态")
    args = parser.parse_args()
    if not args.apply:
        parser.error("执行迁移必须提供 --apply")
    print(json.dumps(MigrateDesktopOpeningState(args.root, args.legacy).migrate(), ensure_ascii=False))


if __name__ == "__main__":
    main()
