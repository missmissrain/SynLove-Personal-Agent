"""功能：在事实服务内读取微信收发状态快照。

实现：只读打开微信状态库，统计 delivery/outbox 并计算活动窗口；调用方不接触 SQLite。
注册参数：repository 为 Facts 装配的微信状态仓储。
"""

import time


class WeixinChannelFact:
    """Facts 服务内的微信状态采集器。"""

    active_window = 300

    def __init__(self, repository):
        """repository 为可选微信状态仓储。"""
        self.repository = repository

    def snapshot(self):
        """无参数；返回微信连接、投递队列与最近活动事实。"""
        now = time.time()
        value = {"connected": False, "db": self.repository.database.path.name if self.repository else None,
                 "delivery": {}, "outbox": {}}
        result = self.repository.channel_activity() if self.repository else None
        if result is None:
            value["reason"] = "数据库不存在"
            return value
        value.update({"delivery": result.get("delivery", {}), "outbox": result.get("outbox", {})})
        last = result.get("last") or 0
        if last >= 100_000_000_000:
            last /= 1000
        age = max(0.0, now - float(last)) if last else None
        value.update({"connected": age is not None and age <= self.active_window,
                      "lastEventAgeSeconds": int(age) if age is not None else None})
        return value
