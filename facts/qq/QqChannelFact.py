"""功能：在事实服务内读取 QQ 网关租约与出站队列快照。

实现：只读打开 QQ 租约库和 outbox 文件，统一生成通道事实；调用方不接触底层存储。
注册参数：root 为主项目根目录；lease_path/outbox_path 可选，默认使用 runtime/dsh 下文件。
"""

import ctypes
import json
import os
import sqlite3
import time
from pathlib import Path


class QqChannelFact:
    """Facts 服务内的 QQ 状态采集器。"""

    still_active = 259
    process_query_limited_information = 0x1000

    def __init__(self, root, lease_path=None, outbox_path=None):
        """root 为主项目根目录；两个路径指定只读状态来源。"""
        self.root = Path(root)
        self.lease_path = Path(lease_path) if lease_path else self.root / "runtime/dsh/qq-gateway-lease.db"
        self.outbox_path = Path(outbox_path) if outbox_path else self.root / "runtime/dsh/qq-outbox.json"

    def _process_alive(self, pid):
        """pid 为 Windows 进程号；返回租约进程是否仍存活。"""
        if not isinstance(pid, int) or pid <= 0 or os.name != "nt":
            return False
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(self.process_query_limited_information, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == self.still_active
        finally:
            kernel32.CloseHandle(handle)

    def _gateway(self):
        """无参数；只读租约库并返回网关租约和存活状态。"""
        value = {"pid": None, "startedAt": None, "alive": False}
        if not self.lease_path.is_file():
            return value
        try:
            uri = "file:%s?mode=ro" % self.lease_path.as_posix()
            with sqlite3.connect(uri, uri=True, timeout=2) as db:
                db.row_factory = sqlite3.Row
                row = db.execute("SELECT pid, started_at FROM gateway_lease WHERE id = 1").fetchone()
        except sqlite3.Error:
            return value
        if row is None:
            return value
        pid = int(row["pid"] or 0)
        started = row["started_at"]
        value.update({"pid": pid or None,
                      "startedAt": int(started) if isinstance(started, (int, float)) else None,
                      "alive": self._process_alive(pid)})
        return value

    def snapshot(self):
        """无参数；返回 QQ 网关、待发队列和最近活动的事实快照。"""
        gateway = self._gateway()
        value = {"connected": bool(gateway["alive"]), "gateway": gateway,
                 "source": self.outbox_path.name, "outbox": {}}
        if not self.outbox_path.is_file():
            value.update({"state": "unconfigured", "reason": "后端队列文件不存在"})
            return value
        try:
            data = json.loads(self.outbox_path.read_text("utf-8"))
        except (OSError, ValueError) as error:
            value.update({"state": "error", "reason": type(error).__name__})
            return value
        rows = data.get("rows") if isinstance(data, dict) else None
        rows = rows if isinstance(rows, list) else []
        counts = {"pending": 0, "failed_terminal": 0}
        latest = 0.0
        for row in rows:
            if not isinstance(row, dict):
                continue
            status = str(row.get("status") or "pending")
            counts[status] = counts.get(status, 0) + 1
            stamp = row.get("created_at") or row.get("next_at") or 0
            if isinstance(stamp, (int, float)):
                latest = max(latest, float(stamp))
        value.update({"outbox": counts, "rows": len(rows),
                      "lastEventAgeSeconds": int(time.time() - latest) if latest else None,
                      "state": "offline" if not gateway["alive"] else ("active" if rows else "idle")})
        return value
