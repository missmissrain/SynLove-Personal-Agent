"""功能：将运维文本通知提交给 Channels 的持久队列。
实现：只调用统一通知客户端，QQ 目标和发送器均由通道服务持有。
注册参数：text 为通知正文；dry_run 默认为 False，仅打印预览。
"""

import sys
import uuid
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kernel.transport.NotificationPublisher import NotificationPublisher


def send_qq_text_message(text, dry_run=False):
    """text 为正文；dry_run 为真时仅预览；返回 Channels 持久入队回执。"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("通知正文无效")
    if dry_run:
        print(f"[QQ][dry-run] {text[:80]}")
        return {"ok": True, "mode": "dry-run"}
    return NotificationPublisher(ROOT).push(text, event_key="manual:" + uuid.uuid4().hex)
