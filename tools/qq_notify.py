"""把一段文字经通道服务发到主人 QQ。

其他脚本只需 `from tools.qq_notify import send_qq_text_message`。
"""

import json
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from channels.QqDeliveryClient import QqDeliveryClient
from channels.NotificationRelay import NotificationRelay


def send_qq_text_message(text, dry_run=False):
    """text 为正文；dry_run 为真时仅预览；返回投递回执。"""
    config = json.loads((ROOT / "newsDigest" / "config" / "newsDigest.json").read_text(encoding="utf-8-sig"))
    openid = str((config.get("push") or {}).get("userOpenid") or "").strip()
    if openid == "":
        raise RuntimeError("newsDigest.json 里没有 push.userOpenid")
    if dry_run:
        print(f"[QQ][dry-run] {text[:80]}")
        return {"ok": True, "mode": "dry-run"}
    pusher = QqDeliveryClient(openid, (config.get("push") or {}).get("allowWakeupFallback", True), root=ROOT)
    relay = NotificationRelay(ROOT, qq_sender=lambda _target, payload: pusher.push(payload["text"]))
    now = time.time()
    return relay.send("qq", openid, text, extra={"deliveryId": "manual:" + str(int(now)),
                                                   "deliveryExpiry": now + 180})
