"""功能：Channels独占写入与读取微信、QQ和会话诊断的结构化探针。
实现：校验、限长和脱敏后写入私有JSONL；读取末尾8MiB，只返回连接判断与追踪所需字段。
注册参数：root 为项目目录；固定私有路径runtime/channels/probes.jsonl；Core事件必须经HTTP提交。
"""
import json
import threading
import re
from collections import deque
from datetime import datetime
from pathlib import Path
from kernel.security.LogRedactor import LogRedactor


class ChannelProbeStore:
    """通道探针文件的唯一仓储，接收HTTP或本服务协议进程的结构化事件。"""

    write_lock = threading.RLock()
    FIELDS = frozenset(("message", "error", "errorType", "pid", "expires_at", "phase", "delivery_id",
        "outbound_id", "session_id", "taskId", "kind", "status", "attempt", "ret", "errcode", "wait_ms",
        "duration_ms", "provider", "model", "from", "to", "outcome", "chars", "count", "items", "text_len",
        "token_hash", "context_token_hash", "has_context_token", "app_id", "app_client_version", "reason",
        "preset", "tools", "missing", "delivery_ids", "users", "turn", "index", "state", "detail"))

    @classmethod
    def _clean_value(cls, value, depth=0):
        """value/depth为诊断字段及嵌套深度；限制大小并逐字符串脱敏，禁止记录凭据字段。"""
        if depth > 3:
            return "[deep]"
        if isinstance(value, str):
            return LogRedactor.redact_text(value)[:400]
        if value is None or isinstance(value, (bool, int, float)):
            return value
        if isinstance(value, list):
            return [cls._clean_value(item, depth + 1) for item in value[:20]]
        if isinstance(value, dict):
            return {str(key): cls._clean_value(item, depth + 1) for key, item in list(value.items())[:30]
                    if str(key).lower().replace("_", "") not in (
                        "token", "contexttoken", "apikey", "accesskey", "password", "clientsecret", "authorization", "cookie")}
        return type(value).__name__

    def append_events(self, rows):
        """rows为最多64条服务事件；先校验全部记录，再持有统一锁写入所属日志。"""
        if not isinstance(rows, list) or not 1 <= len(rows) <= 64:
            raise ValueError("通道探针批量参数无效")
        records = []
        for row in rows:
            if (not isinstance(row, dict) or any(not isinstance(row.get(key), str)
                    or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", row[key]) for key in ("scope", "event"))
                    or not isinstance(row.get("at"), str) or len(row["at"]) > 40
                    or not isinstance(row.get("data", {}), dict)):
                raise ValueError("通道探针事件无效")
            datetime.fromisoformat(row["at"].replace("Z", "+00:00"))
            data = {key: self._clean_value(item) for key, item in row.get("data", {}).items() if key in self.FIELDS}
            records.append({"at": row["at"], "scope": row["scope"], "event": row["event"], "data": data})
        text = "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in records)
        if len(text.encode("utf-8")) > 256 * 1024:
            raise ValueError("通道探针批量正文过大")
        with self.write_lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
        return {"ok": True, "service": "channels", "protocol": 1, "accepted": len(records)}

    TRACE_EVENTS = {("ingress", "poll.messages"), ("state", "delivery.received"),
                    ("state", "delivery.status"), ("inbound", "message.inject"),
                    ("outbound", "turn.start"), ("state", "outbox.enqueued"),
                    ("outbound", "send.attempt"), ("outbound", "send.rejected"),
                    ("outbound", "outbox.sent"), ("outbound", "send.gave_up"),
                    ("outbound", "drain.paused")}

    def __init__(self, root):
        """root 为通道项目目录；记录探针文件位置，不在初始化时打开。"""
        self.path = Path(root) / "runtime/channels/probes.jsonl"

    def recent(self):
        """无参数；返回最多 8 MiB 原始尾部中的脱敏连接证据。"""
        if not self.path.is_file():
            return {"ok": True, "available": False, "rows": []}
        with self.path.open("rb") as stream:
            start = max(0, stream.seek(0, 2) - 8 * 1024 * 1024)
            stream.seek(start)
            lines = stream.read(8 * 1024 * 1024).split(b"\n")
        rows = []
        for line in lines[bool(start):-1]:
            try:
                row = json.loads(line)
                data = row.get("data") if isinstance(row, dict) else None
                if not isinstance(row, dict) or not isinstance(row.get("at"), str):
                    continue
                event = row.get("event")
                if not isinstance(event, str) or not event.startswith(
                        ("poll.", "qq.", "turn.", "agent.", "preset.", "admin.")):
                    continue
                rows.append({"at": row["at"], "scope": row.get("scope"), "event": row.get("event"),
                             "error": LogRedactor.redact_text(row.get("error") or (data.get("error") if isinstance(data, dict) else "") or "")[:160],
                             "data": {key: data[key] for key in ("message", "pid", "expires_at", "phase", "errorType")
                                      if isinstance(data, dict) and key in data}})
            except (ValueError, TypeError, UnicodeDecodeError):
                continue
        return {"ok": True, "available": True, "rows": rows}

    def summary(self, since):
        """since 为起始 epoch 秒；在 Channels 内汇总模型切换、通知任务和代理错误。"""
        if not self.path.is_file():
            return {"ok": True, "available": False}
        if self.path.stat().st_size > 400 * 1024 * 1024:
            return {"ok": True, "available": False, "reason": "日志超过 400 MiB"}
        switches, errors, tasks = 0, 0, set()
        with self.path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict) or datetime.fromisoformat(
                            str(row.get("at") or "").replace("Z", "+00:00")).timestamp() < since:
                        continue
                except (ValueError, TypeError):
                    continue
                scope, event = row.get("scope"), row.get("event")
                if scope == "failover" and event == "model.switched":
                    switches += 1
                elif scope == "agent-task" and event in ("notice.deferred", "notice.delivery_deferred"):
                    data = row.get("data")
                    tasks.add(str(data.get("taskId") or "unknown") if isinstance(data, dict) else "unknown")
                elif scope == "inbound" and event == "agent.error":
                    errors += 1
        return {"ok": True, "available": True, "switches": switches,
                "noticeTasks": len(tasks), "agentErrors": errors}

    def trace(self, delivery_id, limit):
        """delivery_id 为可选投递 ID，limit 为最多扫描的末尾行数；返回脱敏链路事件。"""
        if not self.path.is_file():
            return {"ok": True, "available": False, "target": None, "rows": []}
        with self.path.open(encoding="utf-8", errors="replace") as stream:
            lines = deque(stream, maxlen=limit)
        events = []
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and (row.get("scope"), row.get("event")) in self.TRACE_EVENTS:
                events.append(row)
        target = delivery_id
        if not target:
            for row in reversed(events):
                if row.get("event") == "delivery.received" and isinstance(row.get("data"), dict):
                    target = row["data"].get("delivery_id")
                    break
        rows = []
        for row in events:
            data = row.get("data")
            if not target or not isinstance(data, dict) or target not in json.dumps(data, ensure_ascii=False):
                continue
            detail = {key: str(data[key])[:100] for key in
                      ("delivery_id", "outbound_id", "kind", "status", "attempt", "ret") if key in data}
            rows.append({"at": str(row.get("at") or "")[:40], "scope": row["scope"],
                         "event": row["event"], "detail": detail})
        return {"ok": True, "available": True, "target": target, "rows": rows[-100:]}

    def repair_evidence(self):
        """无参数；从最后 400 条探针生成最多 60 条脱敏自修诊断。"""
        if not self.path.is_file():
            return {"ok": True, "available": False, "lines": []}
        with self.path.open(encoding="utf-8", errors="replace") as stream:
            lines = deque(stream, maxlen=400)
        rows, interesting = [], []
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            data = row.get("data") if isinstance(row.get("data"), dict) else {}
            detail = str(row.get("error") or data.get("error") or data.get("message") or "")[:300]
            record = LogRedactor.redact_text("%s %s.%s %s" % (
                str(row.get("at") or "")[:40], str(row.get("scope") or "")[:40],
                str(row.get("event") or "")[:80], detail))[:300]
            rows.append(record)
            if any(word in line.lower() for word in
                   ("error", "failed", "did not activate", "failed to mount", "skills", "preset")):
                interesting.append(record)
        return {"ok": True, "available": True, "lines": (interesting or rows)[-60:]}
