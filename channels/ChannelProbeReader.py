"""功能：在 Channels 服务内读取微信、QQ 和会话探针的最近记录。
实现：读取现有 JSONL 末尾 8 MiB，只向本机服务提供连接判断所需字段。
注册参数：root 为项目目录；DSH_WEIXIN_PROBE_LOG 可覆盖日志路径，默认 runtime/weixin-probe.log。
"""
import json
import os
from pathlib import Path


class ChannelProbeReader:
    """通道探针文件的唯一对外读取入口。"""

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
