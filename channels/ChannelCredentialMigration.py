"""功能：把旧共享模型配置中的通道凭据迁入 Channels 私有目录。
实现：先写入并校验新文件，备份旧文件后移除通道字段；失败恢复旧文件。
注册参数：root 为个人智能体工程根；默认不连接任何外部服务。
"""

import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

from channels.QqCredentials import QqCredentials
from channels.WeixinCredentials import WeixinCredentials
from kernel.storage.AtomicJson import AtomicJson


class ChannelCredentialMigration:
    """仅迁移微信与 QQ 凭据，不修改模型及其他服务字段。"""

    def __init__(self, root):
        """root 为工程根；定位新旧凭据和备份目录。"""
        self.root = Path(root)
        self.weixin = WeixinCredentials(root)
        self.qq = QqCredentials(root)

    def _read(self, path):
        """path 为历史 JSON 文件；缺失返回空对象，损坏则拒绝迁移。"""
        try:
            value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {}
        if not isinstance(value, dict):
            raise ValueError("历史凭据文件不是 JSON 对象")
        return value

    def migrate(self):
        """无参数；复制并校验通道凭据，备份后清除旧共享字段。"""
        old_config = self._read(self.weixin.old_config)
        old_secret = self._read(self.weixin.old_secret)
        old_qq = self._read(self.qq.old_path)
        legacy_weixin = {**(old_config.get("weixin") or {}),
                         **(old_secret.get("weixin") or {})}
        legacy_qq = [item for item in (old_qq, old_secret.get("qq"), old_config.get("qq"))
                     if item]
        weixin = self.weixin.bootstrap()
        qq = self.qq.read()
        if legacy_weixin and not (
                weixin.get("token") and weixin.get("botId")):
            raise ValueError("微信历史凭据缺少 token 或 botId，未清理旧文件")
        if legacy_qq and not qq:
            raise ValueError("QQ 历史凭据不完整，未清理旧文件")
        for key, value in legacy_weixin.items():
            if value and weixin.get(key) != value:
                raise ValueError("微信新旧凭据冲突，未清理旧文件：" + key)
        for item in legacy_qq:
            expected = self.qq._fields(item)
            if qq != expected:
                raise ValueError("QQ 新旧凭据冲突，未清理旧文件")
        if (weixin.get("token") and weixin.get("botId") and
                (not self.weixin.config_path.is_file() or not self.weixin.secret_path.is_file())):
            self.weixin.save(weixin["token"], weixin["botId"],
                             weixin.get("botUserId", ""), weixin.get("baseURL"))
        if qq and not self.qq.path.is_file():
            self.qq.save(qq)
        if weixin.get("token") and self.weixin.bootstrap().get("token") != weixin["token"]:
            raise RuntimeError("微信新凭据校验失败，未清理旧文件")
        if qq and self.qq.read() != qq:
            raise RuntimeError("QQ 新凭据校验失败，未清理旧文件")

        targets = []
        for path, value in ((self.weixin.old_config, old_config),
                            (self.weixin.old_secret, old_secret),
                            (self.qq.old_path, old_qq)):
            if path == self.qq.old_path:
                if path.is_file() and qq:
                    targets.append((path, None))
            elif path.is_file() and ("weixin" in value or "qq" in value):
                targets.append((path, {key: item for key, item in value.items()
                                       if key not in ("weixin", "qq")}))
        if not targets:
            return {"ok": True, "migrated": bool(weixin or qq), "retiredFiles": 0}
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        backup = self.root / "备份" / ("ChannelCredentialMigrationv1.0-" + stamp)
        backup.mkdir(parents=True, exist_ok=False)
        copies = []
        try:
            for path, _ in targets:
                target = backup / (str(len(copies)) + "-" + path.name)
                shutil.copy2(path, target)
                copies.append((path, target))
            record = {"version": "1.0", "source": [str(path) for path, _ in copies],
                      "backup": [target.name for _, target in copies], "createdAt": stamp}
            (backup / "备份记录.json").write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            (backup / "版本说明.md").write_text(
                "# 通道凭据迁移备份 v1.0\n\n迁移前的共享配置快照。恢复时按备份记录中的顺序复制回原路径。\n",
                encoding="utf-8")
            for path, value in targets:
                if value is None:
                    path.unlink()
                else:
                    AtomicJson.write(path, value)
        except Exception:
            for path, target in copies:
                shutil.copy2(target, path)
            raise
        return {"ok": True, "migrated": True, "retiredFiles": len(targets),
                "backup": str(backup)}


def main():
    """无参数；从显式项目根和配置目录执行迁移，只输出脱敏结果。"""
    import argparse
    parser = argparse.ArgumentParser(description="迁移 SynLove 通道凭据")
    parser.add_argument("--root", required=True, help="个人智能体工程根目录")
    parser.add_argument("--config-dir", required=True, help="待迁移的共享配置目录")
    parser.add_argument("--apply", action="store_true", help="确认执行写入与旧字段清理")
    args = parser.parse_args()
    if not args.apply:
        parser.error("执行迁移必须提供 --apply")
    os.environ["SYNLOVE_MODEL_CONFIG_DIR"] = str(Path(args.config_dir).resolve())
    result = ChannelCredentialMigration(args.root).migrate()
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
