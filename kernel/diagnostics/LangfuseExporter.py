"""功能：把统一日志模块中的脱敏 trace/span 事件异步导出到 Langfuse。

实现：只通过 kernel/transport 的 BinaryHttpClient 访问 Langfuse ingestion API；默认关闭、
有界队列、失败丢弃并保留本地 JSONL。注册参数 manager 的配置由 logging.json 的 langfuse
节点提供，密钥只从 publicKeyEnv/secretKeyEnv 指定的环境变量读取。
"""
import base64
import json
import os
import queue
import threading

from kernel.transport.BinaryHttpClient import BinaryHttpClient


class LangfuseExporter:
    """异步批量导出观测事件，避免外部服务拖慢主链路。"""

    def __init__(self, config=None):
        """config 为 logging.json 的 langfuse 字典；enabled 默认 false。"""
        self.config = config if isinstance(config, dict) else {}
        self.enabled = bool(self.config.get("enabled", False))
        self.queue = queue.Queue(maxsize=max(10, min(10_000, int(self.config.get("maxQueue", 2048)))))
        self.stop_event = threading.Event()
        self.worker = None
        if self.enabled:
            self.worker = threading.Thread(target=self._run, name="SynLoveLangfuse", daemon=True)
            self.worker.start()

    def submit(self, record):
        """record 为已脱敏观测记录；放入有界队列，队列满时返回 False。"""
        if not self.enabled:
            return False
        try:
            self.queue.put_nowait(dict(record))
            return True
        except queue.Full:
            return False

    def _run(self):
        """无参数；后台批量取出事件并发送，外部故障不向业务抛出。"""
        batch = []
        while not self.stop_event.is_set() or not self.queue.empty():
            try:
                batch.append(self.queue.get(timeout=0.2))
            except queue.Empty:
                if batch:
                    self._send(batch)
                    batch = []
                continue
            if len(batch) >= 32:
                self._send(batch)
                batch = []
        if batch:
            self._send(batch)

    def _send(self, records):
        """records 为待发送事件；按 Langfuse ingestion 格式发送并静默处理失败。"""
        public = os.environ.get(str(self.config.get("publicKeyEnv", "LANGFUSE_PUBLIC_KEY")), "")
        secret = os.environ.get(str(self.config.get("secretKeyEnv", "LANGFUSE_SECRET_KEY")), "")
        base = str(self.config.get("baseURL", "https://cloud.langfuse.com")).rstrip("/")
        if not public or not secret or not base.startswith(("https://", "http://")):
            return False
        events = []
        for row in records:
            event_type = "span-create" if row.get("spanId") else "event-create"
            body = {key: value for key, value in row.items() if key not in ("eventId", "kind", "phase")}
            body["name"] = body.get("name") or body.get("event") or "synlove"
            if row.get("traceId"):
                body["traceId"] = row["traceId"]
            if row.get("spanId"):
                body["id"] = row["spanId"]
            events.append({"id": row.get("eventId"), "type": event_type, "body": body})
        auth = base64.b64encode(f"{public}:{secret}".encode("utf-8")).decode("ascii")
        try:
            client = BinaryHttpClient(base, float(self.config.get("timeoutSeconds", 2)),
                                      {"Authorization": "Basic " + auth}, proxy=False)
            client.request("/api/public/ingestion", json.dumps({"batch": events}).encode("utf-8"),
                           "application/json", limit=256 * 1024)
            return True
        except Exception:
            return False

    def close(self):
        """无参数；停止后台线程并尽力发送队列剩余事件。"""
        self.stop_event.set()
        if self.worker is not None:
            self.worker.join(timeout=2)
