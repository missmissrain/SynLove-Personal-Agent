"""功能：按主人画像作息播报主动研究卡片。
实现：读取主动仓储的待播卡片，经过冷却与活跃窗口判断后提交 Channels 持久通知。
注册参数：state 为 ProactiveStateRepository；gateway 为跨服务出口；间隔默认 2 小时。
"""
from datetime import datetime


class ProactiveDelivery:
    """研究卡片的唯一主动播报策略。"""

    def __init__(self, state, gateway, gap_ms=7200000):
        """state/gateway 为主动状态和跨服务出口，gap_ms 为播报最小间隔。"""
        self.state = state
        self.gateway = gateway
        self.gap_ms = int(gap_ms)

    def flush(self, now, last_user_at, rhythm, force=False):
        """now/last_user_at 为毫秒时间，rhythm 为画像作息，force 为显式播报请求。"""
        pending = sorted((row for row in self.state.cards() if row.get("status") == "pending"),
                         key=lambda row: row.get("created_at", 0))
        if not pending:
            return {"status": "empty"}
        active = last_user_at is not None and now - last_user_at <= 600000
        if not force and not active and not rhythm.configured():
            return {"status": "no_rhythm"}
        last = self.state.state().get("last_delivery_at")
        if not force and last is not None and now - last < self.gap_ms:
            return {"status": "cooldown"}
        moment = datetime.fromtimestamp(now / 1000).astimezone()
        if not force and rhythm.sleeping(moment):
            return {"status": "sleep"}
        if not force and not active and not rhythm.good_moment(moment):
            return {"status": "not_good_moment"}
        card = pending[0]
        if not force and now - card.get("created_at", now) < 120000:
            return {"status": "too_new"}
        if not self.gateway.notify(card["text"], card["id"]):
            return {"status": "delivery_failed", "id": card["id"]}
        self.state.mark_sent(card["id"], now)
        self.state.set_state({"last_delivery_at": now})
        return {"status": "sent", "id": card["id"]}
