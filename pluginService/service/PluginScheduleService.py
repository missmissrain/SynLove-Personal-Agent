"""功能：在统一插件宿主领取提醒与新闻计划并保存异步回执。
实现：稳定请求 ID 写插件操作库，每类任务独占；注册参数：root 为项目根，app 为插件应用，registry 默认为根目录服务配置。"""
import concurrent.futures
import threading
import time
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.process.ServiceLease import ServiceLease
from kernel.storage.OperationRepository import OperationRepository
from pluginService.plugins.news.NewsSchedule import NewsSchedule
from pluginService.plugins.reminders.ReminderTick import ReminderTick


class PluginScheduleService:
    """统一插件进程内的计划领取和操作状态。"""

    def __init__(self, root, app, registry=None):
        """root 为项目根；app 为共享插件应用；registry 可注入隔离目录。"""
        self.root, self.app = Path(root), app
        self.registry = registry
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
            old = "digest" if name == "news" else name
            cfg = (self.registry or ServiceCatalog(root=self.root)).get_service(old)
            data_root = (self.root / cfg.get("backendRoot", "../backend-service/businessRuntime")).resolve() \
                if cfg.get("implementation") == "backend" else self.root
            state = data_root / (cfg.get("dataDir") or "runtime/microServices/" + old)
            if name not in self.stores:
                self.stores[name] = OperationRepository(
                    self.root / "runtime/plugins/schedule" / name / "operations.sqlite")
            store = self.stores[name]
            plan = NewsSchedule(data_root, state / "schedule.sqlite") if name == "news" else None
            key = plan.claim_due() if plan else "reminder-tick-" + str(int(time.time() // 30))
            if not key:
                return {"ok": True, "skipped": "notDue"}
            message = {"plugin": name, "action": "run" if plan else "tick"}
            prior = store.begin(key, message)
            if prior and prior["state"] == "unknown":
                return {"ok": False, "errorType": "UnknownOutcome", "key": key}
            if prior is None:
                try:
                    self.pool.submit(self._execute, name, key, store, cfg, data_root, lock)
                except BaseException:
                    store.abort_unsubmitted(key)
                    raise
                lock = None
            if plan:
                plan.confirm_enqueued(key)
            return {"ok": True, "key": key}
        finally:
            if lock is not None:
                lock.release()

    def _execute(self, name, key, store, cfg, data_root, lock):
        """name/key 标识操作；store 保存回执；cfg/data_root 给出业务数据绑定；lock 结束后释放。"""
        try:
            if name == "reminders":
                result = {"fired": ReminderTick(data_root, app=self.app,
                                                  config_path=cfg.get("businessConfigPath")).fire_due()}
            else:
                result = self.app.invoke("news", "run", {})
            store.finish(key, result)
        except Exception as error:
            store.finish(key, {"errorType": type(error).__name__}, "unknown")
        finally:
            lock.release()

    def close(self):
        """无参数；等待已接收的插件任务结束并回收执行池。"""
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.lease.close()
