"""功能：在事实服务内读取 QQ 网关租约与出站队列快照。

实现：由 Facts 的 QQ 仓储生成通道事实。
注册参数：root 为主项目根目录，repository 为 QQ 出站与租约仓储。
"""

import time
from pathlib import Path
from kernel.storage.OperationRepository import OperationRepository
from tools.ProcessProbe import ProcessProbe


class QqChannelFact:
    """Facts 服务内的 QQ 状态采集器。"""

    def __init__(self, root, repository):
        """root 为主项目根目录，repository 管理 QQ 队列与租约。"""
        self.repository = repository
        self.operations = OperationRepository(Path(root) / "runtime/facts/qq-operations.sqlite")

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
        """读取 Facts 的 QQ 租约。账本缺失时返回空。"""
        if self.repository.database.path.is_file():
            return self.repository.get_lease({})["lease"]

    def snapshot(self):
        """返回 QQ 网关、待发队列和最近活动的事实快照。"""
        result = self.repository.channel_activity()
        if result is None:
            return {"connected": False, "state": "unknown", "gateway": self._gateway(None), "outbox": {}}
        counts, latest, lease = result
        return self._summary(self.repository.database.path.name, self._gateway(lease), counts, sum(counts.values()), latest)

    @staticmethod
    def _summary(source, gateway, counts, size, latest):
        """source、gateway、counts、size、latest 分别为来源、租约、计数、总量与活动时间。"""
        return {"connected": gateway["alive"], "gateway": gateway, "source": source, "outbox": counts,
                "rows": size, "lastEventAgeSeconds": max(0, int(time.time() - latest)) if latest else None,
                "state": "offline" if not gateway["alive"] else ("active" if size else "idle")}
