"""功能：记忆插件的受控管理操作与持久幂等回执。
实现：先占用稳定请求 ID，再调用唯一记忆插件；崩溃后的不确定结果不自动重放清空操作。
注册参数：apply 为记忆插件管理动作，root 为项目根；操作记录保存在 runtime/pluginService。
"""
import threading
from pathlib import Path

from kernel.storage.OperationRepository import OperationRepository


class MemoryAdminService:
    """隔离记忆管理路由的身份、请求去重与操作结果。"""

    def __init__(self, apply, root):
        """apply 为所属插件的管理动作，root 为项目根；建立操作仓储。"""
        self.apply = apply
        self.store = OperationRepository(Path(root) / "runtime/pluginService/memoryAdmin.sqlite")
        self.lock = threading.Lock()

    def call(self, body):
        """body 为含 requestId、action 和操作参数的对象；重复请求只返回原回执。"""
        if not isinstance(body, dict) or not isinstance(body.get("requestId"), str) \
                or not 1 <= len(body["requestId"]) <= 128:
            raise ValueError("记忆管理请求需要稳定 requestId")
        key = body["requestId"]
        params = {name: value for name, value in body.items() if name != "requestId"}
        if params.get("action") not in ("stats", "overview", "clear", "summary-state",
                                        "graph-backfill-request", "graph-backfill-status", "graph-backfill-ack"):
            raise ValueError("记忆管理动作无效")
        with self.lock:
            previous = self.store.begin(key, params)
            if previous is not None:
                if previous["state"] != "done" or previous["result"] is None:
                    raise RuntimeError("记忆管理结果不确定，拒绝重放")
                return previous["result"]
            try:
                result = self.apply(params)
            except BaseException:
                self.store.finish(key, None, "unknown")
                raise
            self.store.finish(key, result)
            return result
