"""功能：在主动服务内统一调度画像研究、研究卡片播报和记事簿提醒。
实现：单线程与非阻塞互斥防止重复派发；业务依次调用记忆、抓取、模型、通道服务。
注册参数：root 为项目根；registry/state/gateway 可注入；interval 默认 60 秒。
"""
import logging
import os
import threading
import time
from pathlib import Path

from proactive.NotebookNudge import NotebookNudge
from proactive.ProfileRhythm import ProfileRhythm
from proactive.ProactiveDelivery import ProactiveDelivery
from proactive.ProactiveResearchGateway import ProactiveResearchGateway
from proactive.ProactiveResearcher import ProactiveResearcher
from proactive.ProactiveStateRepository import ProactiveStateRepository


class ProactiveResearchTick:
    """主动研究与播报的唯一周期执行器。"""

    def __init__(self, root, registry=None, interval=60, timeout=1800, state=None, gateway=None,
                 researcher=None, delivery=None, nudge=None):
        """root/registry 为项目根与服务目录；interval/timeout 为秒；其他参数为可注入替身。"""
        self.root = Path(root)
        self.registry = registry
        self.interval = max(15, int(interval))
        self.timeout = max(1, float(timeout))
        self.state = state or ProactiveStateRepository(root)
        self.gateway = gateway
        self.researcher = researcher
        self.delivery = delivery
        self.nudge = nudge
        self.stop_event = threading.Event()
        self.tick_lock = threading.Lock()
        self.thread = None
        self.last_result = None
        self.last_error = None

    def _runtime(self):
        """无参数；首次执行时装配跨服务客户端及研究和播报策略。"""
        if self.gateway is None:
            self.gateway = ProactiveResearchGateway(self.root, self.registry)
        if self.researcher is None:
            self.researcher = ProactiveResearcher(self.root, self.gateway, self.state)
        if self.delivery is None:
            self.delivery = ProactiveDelivery(self.state, self.gateway)
        if self.nudge is None:
            self.nudge = NotebookNudge(self.root, self.gateway)

    def run_once(self):
        """无参数；执行研究和播报，记录具体状态而不将失败伪装成已受理。"""
        if not self.tick_lock.acquire(blocking=False):
            return {"ok": True, "skipped": "busy"}
        try:
            self._runtime()
            now = int(time.time() * 1000)
            force = self.state.force_requested("once")
            force_nudge = self.state.force_requested("nudge")
            person = self.gateway.graph()
            notes = str((person or {}).get("notes") or "")
            rhythm = ProfileRhythm(notes)
            last_user_at = self.gateway.last_user_at()
            research = self.researcher.run_due(now, force)
            delivery = self.delivery.flush(now, last_user_at, rhythm, force_nudge)
            nudge = self.nudge.flush(now, last_user_at, rhythm, force_nudge)
            value = {"ok": True, "research": research, "delivery": delivery,
                     "nudge": nudge, "at": now}
            if force and research.get("status") != "temporary_failure":
                self.state.clear_force("once")
            if force_nudge and nudge.get("status") not in ("model_failed", "delivery_failed"):
                self.state.clear_force("nudge")
            self.last_result = value
            self.last_error = None
            return value
        except Exception as error:
            self.last_error = {"type": type(error).__name__, "at": time.time()}
            raise
        finally:
            self.tick_lock.release()

    def _loop(self):
        """无参数；周期运行研究，失败记录后继续下一轮。"""
        while not self.stop_event.is_set():
            try:
                self.run_once()
            except Exception:
                logging.getLogger("synlove.proactive").exception("主动研究 tick 失败")
            self.stop_event.wait(self.interval)

    def start(self):
        """无参数；仅启动一条主动研究线程。"""
        if os.environ.get("DSH_PROACTIVE_ENABLED", "1") == "0":
            return
        if self.thread is not None and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="SynLoveResearchTick")
        self.thread.start()

    def stop(self):
        """无参数；通知调度停止并等待当前网络请求。"""
        self.stop_event.set()
        if self.thread is not None and threading.current_thread() is not self.thread:
            self.thread.join(timeout=2)
