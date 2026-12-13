"""功能：显式迁移旧后台通知文件到Channels持久QQ出站队列，保留原稳定幂等键。
实现：默认只预览；停旧消费者后apply，逐文件备份、持久确认后才删除原件。
注册参数：--root为Channels根、--legacy为明确旧收件箱；不扫描用户目录或操作其他进程。
"""
import argparse
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from channels.connectors.ConnectorProcess import ConnectorProcess


class NotificationInboxMigration:
    """离线迁移旧传递载体，不在运行时保留第二个通知消费者。"""

    def __init__(self, root, legacy):
        """root/legacy为显式服务根及旧收件箱目录；只处理固定64位通知ID文件。"""
        self.root = Path(root).resolve()
        self.legacy = Path(legacy).resolve()

    def migrate(self, apply=False):
        """apply为显式写入开关；先校验全部来源，入队确认且原件未变后才删除已处理文件。"""
        if not self.legacy.is_dir():
            raise FileNotFoundError("显式指定的旧通知收件箱不存在")
        items = []
        for path in sorted(self.legacy.glob("*.json")):
            if not re.fullmatch("[a-f0-9]{64}\\.json", path.name):
                continue
            data = path.read_bytes()
            row = json.loads(data.decode("utf-8-sig"))
            if (not isinstance(row, dict) or not isinstance(row.get("id"), str) or row["id"] + ".json" != path.name
                    or not isinstance(row.get("text"), str) or not 0 < len(row["text"]) <= 30000
                    or not isinstance(row.get("target"), dict) or not row["target"].get("userOpenid")):
                raise ValueError("旧通知文件格式无效")
            items.append((path, data, row))
        if not apply or not items:
            return {"ok": True, "applied": False, "files": len(items)}
        backup = self.root / "备份" / ("NotificationInboxv1.0-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f"))
        backup.mkdir(parents=True)
        for path, data, _ in items:
            (backup / path.name).write_bytes(data)
        (backup / "版本记录.json").write_text(json.dumps({"version": 1,
                "files": [path.name for path, _, _ in items]}, indent=2), encoding="utf-8")
        (backup / "说明.md").write_text("原通知备份；已排队投递不能通过恢复原文件撤销。稳定幂等键防止重放。\n", encoding="utf-8")
        actor = ConnectorProcess.for_root(self.root)
        moved = 0
        try:
            for path, data, row in items:
                result = actor.call("qq.enqueue", {"reply": {"text": row["text"], "target": row["target"],
                                    "dedupeKey": "backend-" + row["id"]}}, uuid.uuid4().hex)
                if not result.get("ok") or not (result.get("value") or {}).get("id"):
                    raise RuntimeError("QQ队列尚未确认旧通知，原件保留")
                if path.read_bytes() != data:
                    raise RuntimeError("旧通知在迁移期间变化，拒绝删除")
                path.unlink()
                moved += 1
        finally:
            actor.close()
        return {"ok": True, "applied": True, "files": moved, "backup": str(backup)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线迁移旧通知收件箱，默认仅预览")
    parser.add_argument("--root", required=True)
    parser.add_argument("--legacy", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    print(json.dumps(NotificationInboxMigration(args.root, args.legacy).migrate(args.apply), ensure_ascii=False))
