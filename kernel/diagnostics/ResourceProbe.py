"""功能：采集任务和跨度的 CPU、内存、进程及可选 GPU 资源指标。

实现：优先使用标准库读取进程 CPU/内存，GPU 通过 nvidia-smi 非阻塞尝试；不可用时
返回明确的 unavailable 状态。注册参数 manager 为 LogManager，默认采样当前进程。
"""
import os
import json
import time
from pathlib import Path
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessLaunch import ProcessTimeout


class ResourceProbe:
    """低开销资源采样器，不因监控失败影响业务。"""

    def __init__(self, manager, pid=None):
        """manager 为日志管理器；pid 为进程号，默认当前进程。"""
        self.manager = manager
        self.pid = int(pid or os.getpid())
        self.started = time.monotonic()
        self.cpu_start = time.process_time()
        self.process_manager = ProcessManager(Path(__file__).resolve().parents[2])

    def snapshot(self):
        """无参数；返回当前进程 CPU 时间、内存和可选 GPU 快照。"""
        result = {"pid": self.pid, "cpuSeconds": round(time.process_time() - self.cpu_start, 6),
                  "elapsedSeconds": round(time.monotonic() - self.started, 6)}
        try:
            import resource
            result["rssBytes"] = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * (1024 if os.name != "nt" else 1)
        except (ImportError, OSError):
            result["rssBytes"] = None
        result["gpu"] = self._gpu()
        return result

    def _gpu(self):
        """无参数；读取 nvidia-smi 的显存摘要，驱动不可用时返回 unavailable。"""
        try:
            completed = self.process_manager.run(
                ["nvidia-smi", "--query-gpu=index,memory.used,memory.total,utilization.gpu",
                 "--format=csv,noheader,nounits"], timeout=0.8, check=False)
            if completed.returncode != 0:
                return {"state": "unavailable"}
            rows = []
            output = completed.stdout.decode("utf-8", errors="replace") if isinstance(completed.stdout, bytes) else str(completed.stdout)
            for line in output.splitlines():
                parts = [item.strip() for item in line.split(",")]
                if len(parts) == 4:
                    rows.append({"index": parts[0], "usedMiB": float(parts[1]), "totalMiB": float(parts[2]), "utilization": float(parts[3])})
            return {"state": "ok", "devices": rows}
        except (OSError, ValueError, RuntimeError, ProcessTimeout):
            return {"state": "unavailable"}

    def finish(self, event, **fields):
        """event 为资源采样事件；fields 为任务元数据；写入结束资源指标。"""
        fields["resource"] = json.dumps(self.snapshot(), ensure_ascii=False, separators=(",", ":"))
        return self.manager.emit(event, kind="node", phase="event", **fields)
