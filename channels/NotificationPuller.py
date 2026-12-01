"""功能：接收后台新闻与提醒结果，持久落盘之后确认远端。
实现：通道服务串行接收，保持稳定通知 ID 和 QQ 收件箱格式。
注册参数：root 为安装根，实例目录从 RuntimePaths 解析。
"""

import json
import os
import logging
import re
import time
from pathlib import Path
from kernel.process.ServiceLease import ServiceLease
from microServices.ServiceTransport import ServiceTransport
from kernel.registry.ServiceCatalog import ServiceCatalog
from services.RuntimePaths import RuntimePaths


class NotificationPuller:
    """远端至少一次传递，本机消息队列按稳定ID去重；没有配置目标时保留远端结果。"""

    def __init__(self, root):
        """root为个人实例根目录，私人目标账号只从本机配置读取。"""
        self.root = Path(root)

    def run_background(self, closed, interval=30):
        """closed 为停止事件，interval 为轮询间隔；同一时刻只接收一批。"""
        log = logging.getLogger("synlove.message")
        while not closed.is_set():
            try:
                result = self.pull_results(closed)
                if result.get("errors"):
                    log.warning("后台通知接收失败：%s", ", ".join(result["errors"]))
            except Exception:
                log.exception("后台通知接收失败")
            closed.wait(interval)

    def pull_results(self, closed=None):
        """closed 可选停止事件；最多接收40条，先持久落盘再提交远端确认。"""
        deadline = time.monotonic() + 240
        registry = ServiceCatalog()
        inbox = RuntimePaths(self.root).home / "backendNotifications"
        inbox.mkdir(parents=True, exist_ok=True)
        try:
            lease = ServiceLease(inbox / "pull.lock").acquire()
        except RuntimeError:
            return {"accepted": 0, "busy": True}
        try:
            path = self.root / "newsDigest" / "config" / "newsDigest.json"
            config = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
            target = str(config.get("push", {}).get("userOpenid", "")).strip()
            if not target:
                return {"accepted": 0, "reason": "尚未配置本机通知接收人"}
            count, errors = 0, []
            for name in ("reminders", "digest"):
                if time.monotonic() >= deadline or (closed is not None and closed.is_set()):
                    break
                cfg = registry.get_service(name)
                if cfg["management"] != "external":
                    continue
                try:
                    transport = ServiceTransport(cfg)
                    data = json.loads(transport.request("GET", "/notifications"))
                    for row in data["items"][:20]:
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
                        transport.request("POST", "/notifications/" + ident + "/ack", b"{}")
                        count += 1
                except Exception as error:
                    errors.append(name + ":" + type(error).__name__)
            return {"accepted": count, "errors": errors}
        finally:
            lease.close()
