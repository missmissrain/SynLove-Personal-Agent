"""功能：在 Channels 服务内读取微信、QQ 和会话探针的最近记录。
实现：读取现有 JSONL 末尾 8 MiB，只向本机服务提供连接判断所需字段。
注册参数：root 为项目目录；DSH_WEIXIN_PROBE_LOG 可覆盖日志路径，默认 runtime/weixin-probe.log。
"""
import json
import os
from collections import deque
from datetime import datetime
from pathlib import Path
from kernel.security.LogRedactor import LogRedactor


class ChannelProbeReader:
    """通道探针文件的唯一对外读取入口。"""

    TRACE_EVENTS = {("ingress", "poll.messages"), ("state", "delivery.received"),
                    ("state", "delivery.status"), ("inbound", "message.inject"),
                    ("outbound", "turn.start"), ("state", "outbox.enqueued"),
                    ("outbound", "send.attempt"), ("outbound", "send.rejected"),
                    ("outbound", "outbox.sent"), ("outbound", "send.gave_up"),
                    ("outbound", "drain.paused")}

    def __init__(self, root):
        """root 为通道项目目录；记录探针文件位置，不在初始化时打开。"""
        self.path = Path(os.environ.get("DSH_WEIXIN_PROBE_LOG") or Path(root) / "runtime/weixin-probe.log")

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
                             "error": str(row.get("error") or "")[:160],
                             "data": {key: data[key] for key in ("message", "pid", "expires_at")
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
