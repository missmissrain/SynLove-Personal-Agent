"""读取通道连接证据。root 为项目目录，lease 和 alive 分别读取租约及检查进程。"""
import json
import os
import time
from datetime import datetime
from pathlib import Path

from services.RuntimePaths import RuntimePaths


class ChannelConnections:
    """在 Facts 内合并租约、网关进程与最近探针，向界面发布连接结论。"""

    def __init__(self, root, lease, alive):
        """root 为项目路径，lease 读取微信租约，alive 检查指定进程是否存活。"""
        self.root, self.lease, self.alive = Path(root), lease, alive
        self.paths = RuntimePaths(root)
        self.probe = Path(os.environ.get("DSH_WEIXIN_PROBE_LOG") or self.root / "runtime/weixin-probe.log")

    @staticmethod
    def _json(path):
        """path 为可选配置，只读取对象，不返回配置原文给客户端。"""
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}

    def _evidence(self):
        """从日志尾部最多读取 8MiB，按时间选取最后完整记录。"""
        latest = {}
        try:
            with self.probe.open("rb") as stream:
                start = max(0, stream.seek(0, 2) - 8 * 1024 * 1024)
                stream.seek(start)
                lines = stream.read(8 * 1024 * 1024).split(b"\n")
        except OSError:
            return latest
        for line in lines[bool(start):-1]:
            try:
                row = json.loads(line)
                event = row.get("event", "")
                channel = "qq" if event == "qq.gateway" else None
                if row.get("scope") == "ingress" and event.startswith("poll."):
                    channel = "weixin"
                if channel:
                    stamp = datetime.fromisoformat(row["at"].replace("Z", "+00:00")).timestamp()
                    if stamp >= latest.get(channel, (0, None))[0]:
                        latest[channel] = (stamp, row)
            except (ValueError, TypeError, AttributeError, KeyError):
                continue
        return latest

    def snapshot(self):
        """返回微信鉴权与轮询结论、QQ 网关连接结论，不暴露底层记录。"""
        secrets = self._json(self.root / "config/secrets.json")
        config = self._json(self.root / "config/modelConfig.json")
        observed = self.lease()
        lease = observed or {}
        now = time.time()
        start = (lease.get("process_started_at") or 0) / 1000
        age = now - (lease.get("heartbeat_at") or 0) / 1000
        live = 0 <= age < 90 and self.alive(lease.get("pid"))
        evidence = self._evidence()
        wx, qq = "unknown", "unknown"
        if not ((secrets.get("weixin") or {}).get("token") or (config.get("weixin") or {}).get("token")):
            wx = "unconfigured"
        elif observed is not None and not live:
            wx = "offline"
        elif live and "weixin" in evidence:
            stamp, row = evidence["weixin"]
            if stamp >= start and 0 <= now - stamp < 120:
                event = row["event"]
                wx = "reconnecting"
                if event in ("poll.session_timeout", "poll.auth_required"):
                    wx = "auth"
                if event in ("poll.idle", "poll.messages", "poll.long_poll_timeout"):
                    wx = "connected"
        try:
            pid = int(self.paths.qq_lock.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pid = None
        credentials = secrets.get("qq") or {}
        if not (credentials.get("appId") and credentials.get("clientSecret")):
            qq = "unconfigured"
        elif not self.alive(pid):
            qq = "offline"
        elif live and pid == lease.get("pid") and "qq" in evidence:
            stamp, row = evidence["qq"]
            if start <= stamp <= now:
                message = str((row.get("data") or {}).get("message", ""))
                qq = "connected" if message == "gateway READY" or any(
                    word in message for word in ("心跳已确认", "已连接")) else "reconnecting"
        return {"weixin": wx, "qq": qq}
