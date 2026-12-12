"""功能：接收后台新闻与提醒结果，持久落盘之后确认远端。
实现：经Facts通知接口串行接收，保持稳定通知ID、先落盘再确认及QQ收件箱格式。
注册参数：root为安装根，notifications可注入Facts客户端，实例目录从RuntimePaths解析。
"""

import json
import os
import logging
import re
import threading
import time
from pathlib import Path
from kernel.process.ServiceLease import ServiceLease
from facts.NotificationClient import NotificationClient
from kernel.registry.RuntimePaths import RuntimePaths
from channels.ChannelTargetConfig import ChannelTargetConfig


class NotificationPuller:
    """远端至少一次传递，本机消息队列按稳定ID去重；没有配置目标时保留远端结果。"""

    def __init__(self, root, notifications=None):
        """root为个人实例根，notifications为可注入Facts客户端；私人目标只从本机配置读取。"""
        self.root = Path(root)
        self.notifications = notifications
        self.wakeup = threading.Event()

    def notify(self):
        """无参数；通知接收线程立即检查新入队结果，周期轮询仍负责离线补偿。"""
        self.wakeup.set()

    def run_background(self, closed, interval=30):
        """closed 为停止事件，interval 为轮询间隔；同一时刻只接收一批。"""
        log = logging.getLogger("synlove.message")
        while not closed.is_set():
            self.wakeup.clear()
            try:
                result = self.pull_results(closed)
                if result.get("errors"):
                    log.warning("后台通知接收失败：%s", ", ".join(result["errors"]))
            except Exception:
                log.exception("后台通知接收失败")
            self.wakeup.wait(interval)

    def pull_results(self, closed=None):
        """closed 可选停止事件；最多接收40条，先持久落盘再提交远端确认。"""
        deadline = time.monotonic() + 240
        inbox = RuntimePaths(self.root).home / "backendNotifications"
        inbox.mkdir(parents=True, exist_ok=True)
        try:
            lease = ServiceLease(inbox / "pull.lock").acquire()
        except RuntimeError:
            return {"accepted": 0, "busy": True}
        try:
            target = ChannelTargetConfig(self.root).read("qq").get("userOpenid", "")
            if not target:
                return {"accepted": 0, "reason": "尚未配置本机通知接收人"}
            store = self.notifications or NotificationClient(self.root)
            count, errors = 0, []
            for _ in range(2):
                if time.monotonic() >= deadline or (closed is not None and closed.is_set()):
                    break
                try:
                    rows = store.pending()
                    if not rows:
                        break
                    for row in rows[:20]:
                        if time.monotonic() >= deadline or (closed is not None and closed.is_set()):
                            break
                        ident = row["id"]
                        if not re.fullmatch("[a-f0-9]{64}", ident):
                            raise ValueError("非法远端通知ID")
                        text = row["text"]
                        if not isinstance(text, str) or not 0 < len(text) <= 30000:
                            raise ValueError("非法远端通知正文")
                        item = {"id": ident, "text": text, "target": {"userOpenid": target}}
                        final = inbox / (ident + ".json")
                        temp = inbox / (ident + ".tmp")
                        with temp.open("w", encoding="utf-8") as handle:
                            json.dump(item, handle, ensure_ascii=False)
                            handle.flush()
                            os.fsync(handle.fileno())
                        os.replace(temp, final)
                        store.acknowledge(ident)
                        count += 1
                except Exception as error:
                    errors.append("facts:" + type(error).__name__)
                    break
            return {"accepted": count, "errors": errors}
        finally:
            lease.close()
