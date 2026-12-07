"""功能：在事实服务内读取 QQ 网关租约与出站队列快照。

实现：只读打开 QQ 租约库和 outbox 文件，统一生成通道事实；调用方不接触底层存储。
注册参数：root 为主项目根目录；lease_path/outbox_path 可选，默认使用 runtime/dsh 下文件。
"""

import json
import os
import time
from pathlib import Path
from facts.qq.QqGatewayRepository import QqGatewayRepository
from kernel.storage.OperationRepository import OperationRepository
from services.RuntimePaths import RuntimePaths
from tools.ProcessProbe import ProcessProbe


class QqChannelFact:
    """Facts 服务内的 QQ 状态采集器。"""

    def __init__(self, root, lease_path=None, outbox_path=None, repository=None, remote=False):
        """root 为主项目根，两个路径覆盖本地来源；remote 模式读取所属 repository。"""
        home = RuntimePaths(root).home
        self.outbox_path = Path(outbox_path or os.environ.get("DSH_QQ_OUTBOX") or home / "qq-outbox.json")
        self.lease_store = QqGatewayRepository(lease_path or home / "qq-gateway-lease.db")
        self.repository, self.remote = repository, remote
        self.operations = OperationRepository(Path(root) / "runtime/facts/qq-operations.sqlite") if repository else None

    @staticmethod
    def _gateway(row):
        """row 为已读租约，提取 PID 与存活状态。"""
        value = {"pid": None, "startedAt": None, "alive": False}
        if row is None:
            return value
        pid = int(row["pid"] or 0)
        started = row["started_at"]
        value.update({"pid": pid or None,
                      "startedAt": int(started) if isinstance(started, (int, float)) else None,
                      "alive": ProcessProbe.process_alive(pid, strict=True)})
        return value

    def read_lease(self):
        """读取当前模式的 QQ 租约。账本缺失时返回空。"""
        if not self.remote:
            row = self.lease_store.get()
            return dict(row) if row else None
        if self.repository and self.repository.database.path.is_file():
            return self.repository.get_lease({})["lease"]

    def snapshot(self):
        """无参数；返回 QQ 网关、待发队列和最近活动的事实快照。"""
        if self.remote:
            result = self.repository.channel_activity() if self.repository else None
            if result is None:
                return {"connected": False, "state": "unknown", "gateway": self._gateway(None), "outbox": {}}
            counts, latest, lease = result
            return self._summary(self.repository.database.path.name, self._gateway(lease), counts, sum(counts.values()), latest)
        gateway = self._gateway(self.read_lease())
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
        return self._summary(self.outbox_path.name, gateway, counts, len(rows), latest)

    @staticmethod
    def _summary(source, gateway, counts, size, latest):
        """source、gateway、counts、size、latest 分别为来源、租约、计数、总量与活动时间。"""
        return {"connected": gateway["alive"], "gateway": gateway, "source": source, "outbox": counts,
                "rows": size, "lastEventAgeSeconds": max(0, int(time.time() - latest)) if latest else None,
                "state": "offline" if not gateway["alive"] else ("active" if size else "idle")}
