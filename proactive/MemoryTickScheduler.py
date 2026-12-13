"""功能：由主动行动服务统一安排时间线摘要与知识图谱的周期检查。
实现：每隔五分钟在本服务内分别计算图谱与时间线摘要，数据仍由记忆插件持久化。
注册参数：root 为项目根；interval 默认 300 秒；graph/summary 可注入执行器。
"""
import threading
import time
import logging
from pathlib import Path

from proactive.GraphTickService import GraphTickService
from proactive.TimelineSummaryService import TimelineSummaryService


class MemoryTickScheduler:
    """拥有记忆后台检查的唯一定时器，执行细节通过受控服务接口调用。"""

    def __init__(self, root, interval=300, summary=None, graph=None):
        """root 为项目根，interval 为轮询秒数，summary/graph 为执行器。"""
        self.root = Path(root)
        self.interval = max(30, int(interval))
        self.summary = summary
        self.graph = graph
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.thread = None
        self.last_result = None
        self.last_error = None

    def run_once(self):
        """无参数；分别执行图谱和摘要，逐项记录失败，不让一项阻断另一项。"""
        if not self.lock.acquire(blocking=False):
            return {"graph": None, "timeline": [], "errors": {"scheduler": "busy"}}
        try:
            return self._run_once()
        finally:
            self.lock.release()

    def _run_once(self):
        """无参数；持锁执行一轮图谱与摘要并记录逐项回执。"""
        errors = {}
        graph = None
        dates = []
        try:
            if self.graph is None:
                self.graph = GraphTickService(self.root)
            graph = self.graph.run_once()
        except Exception as error:
            errors["graph"] = type(error).__name__
        try:
            if self.summary is None:
                self.summary = TimelineSummaryService(self.root)
            dates = self.summary.run_once()
        except Exception as error:
            errors["timeline"] = type(error).__name__
        self.last_result = {"at": time.time(), "completed": not errors,
                            "timelineDays": len(dates), "graphUpdated": graph is not None}
        self.last_error = {"at": time.time(), "errors": errors} if errors else None
        return {"graph": graph, "timeline": dates, "errors": errors}

    def _loop(self):
        """无参数；按周期串行检查，失败记录类型并继续等待下一轮。"""
        while not self.stopped.is_set():
            try:
                self.run_once()
            except Exception as error:
                self.last_error = {"at": time.time(), "type": type(error).__name__}
                logging.getLogger("synlove.proactive.memory").warning(
                    "记忆检查失败：%s", type(error).__name__)
            self.stopped.wait(30 if self.last_error else self.interval)

    def start(self):
        """无参数；只启动一条后台定时线程。"""
        if self.thread and self.thread.is_alive():
            return self
        self.stopped.clear()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="SynLoveMemoryTick")
        self.thread.start()
        return self

    def stop(self):
        """无参数；阻止后续检查，等待所属在途任务退出后才能释放服务数据。"""
        self.stopped.set()
        if self.thread is not None and threading.current_thread() is not self.thread:
            self.thread.join()
