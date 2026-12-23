"""功能：在统一插件宿主领取提醒与新闻计划并保存异步回执。
实现：稳定请求 ID 写插件操作库，每类任务独占；注册参数：root 为项目根，app 为插件应用。"""
import concurrent.futures
import threading
import time
from pathlib import Path

from kernel.process.ServiceLease import ServiceLease
from kernel.storage.OperationRepository import OperationRepository


class PluginScheduleService:
    """统一插件进程内的计划领取和操作状态。"""

    def __init__(self, root, app):
        """root 为项目根；app 为共享插件应用，日程数据仅由所属插件读取。"""
        self.root, self.app = Path(root), app
        self.lease = ServiceLease(self.root / "runtime/plugins/schedule/service.lock").acquire()
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        self.locks = {name: threading.Lock() for name in ("reminders", "news")}
        self.stores = {}

    def tick(self, name):
        """name 为 reminders 或 news；领取后异步执行，返回持久请求 ID 或跳过原因。"""
        if name not in self.locks:
            raise ValueError("未知计划插件")
        self.app.plugin(name)
        lock = self.locks[name]
        if not lock.acquire(False):
            return {"ok": True, "skipped": "busy"}
        try:
            if name not in self.stores:
                self.stores[name] = OperationRepository(
                    self.root / "runtime/plugins/schedule" / name / "operations.sqlite")
            store = self.stores[name]
            key = (self.app.invoke("news", "claim_due", {})["key"] if name == "news" else
                   "reminder-tick-" + str(int(time.time() // 30)))
            if not key:
                return {"ok": True, "skipped": "notDue"}
            message = {"plugin": name, "action": "run" if name == "news" else "tick"}
            prior = store.begin(key, message)
            if prior and prior["state"] == "unknown":
                return {"ok": False, "errorType": "UnknownOutcome", "key": key}
            if prior and prior["state"] == "done" and name == "news":
                self.app.invoke("news", "confirm_enqueued", {"key": key})
            if prior is None:
                try:
                    self.pool.submit(self._execute, name, key, store, lock)
                except BaseException:
                    store.abort_unsubmitted(key)
                    raise
                lock = None
            return {"ok": True, "key": key}
        finally:
            if lock is not None:
                lock.release()

    def _execute(self, name, key, store, lock):
        """name/key 标识操作；store 保存回执；lock 结束后释放。"""
        try:
            result = self.app.invoke(name, "tick" if name == "reminders" else "run", {})
            if isinstance(result, dict) and (result.get("ok") is False or result.get("isError") is True):
                raise RuntimeError("插件计划执行返回失败回执")
            store.finish(key, result)
        except Exception as error:
            store.finish(key, {"errorType": type(error).__name__}, "unknown")
        else:
            if name == "news":
                # 结果已持久化后先释放调度锁；后续 tick 由新闻库返回 notDue，避免
                # done 状态与锁释放之间出现短暂 busy 竞态，同时不重复执行新闻任务。
                lock.release()
                lock = None
                try:
                    self.app.invoke("news", "confirm_enqueued", {"key": key})
                except Exception:
                    # 执行结果已持久化为 done；下一次 tick 沿原 key 重试确认，不能重跑新闻。
                    pass
        finally:
            lock.release()

    def close(self):
        """无参数；等待已接收的插件任务结束并回收执行池。"""
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.lease.close()
