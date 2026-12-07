"""功能：主动服务的开口决策与预算运行时，90秒一轮判断是否需要主动交流。

注册参数 root 为主项目 Path、config 为可选配置；默认读 config/screenInitiative.json。
本类不合成语音、不播放：判断完成后把投递请求交给消息层 /v1/initiative。
消息层不可用时按「忙」处理（不打扰），并把失败写进状态，不静默当作成功。
"""
import json
import threading
import time
from pathlib import Path

from kernel.transport.HttpJson import JsonHttpClient
from kernel.registry.ServiceCatalog import ServiceCatalog
from screenInitiative.screenInitiative import ScreenInitiative
from proactive.AudioRouteService import AudioRouteService


class ActivationRuntime:
    """主动激活的判断者，唯一持有开口预算与最近判断。"""

    def __init__(self, root, config=None, registry=None, routes=None):
        """root为项目根；config/registry为配置；routes复用主动宿主唯一偏好实例。"""
        self.root = Path(root)
        self.config = dict(config or {})
        cfg = (registry or ServiceCatalog(root=self.root)).get_service("channels")
        self.message = cfg["baseURL"].removesuffix("/v1")
        self.routes = routes or AudioRouteService(self.root)
        self.initiative = ScreenInitiative(self.root, deliver=self._deliver,
                                           busy=self._busy, audio_router=self.routes)

    def start(self):
        """无参数；启动 90 秒判断线程，返回自身。"""
        self.initiative.start_worker()
        return self

    def stop(self):
        """无参数；停止并等待当前观察轮次收尾，释放宿主锁前不遗留观察或投递线程。"""
        self.initiative.stop.set()
        if self.initiative.thread and self.initiative.thread is not threading.current_thread():
            self.initiative.thread.join()

    def snapshot(self):
        """无参数；返回当前判断状态、预算与最近一次结果。"""
        status = dict(getattr(self.initiative, "status", {}) or {})
        state = getattr(self.initiative, "state", {}) or {}
        return {"updatedAt": time.time(), "status": status,
                "chatsToday": state.get("chats", 0),
                "lastChat": state.get("lastChat", 0),
                "modelCallsThisHour": len(state.get("calls") or []),
                "lastDecision": getattr(self.initiative, "last_decision", None)}

    def fresh_route(self, device_id):
        """device_id 为观察设备；返回按当前状态重算的路由，供消息层播放前复核。"""
        return self.initiative.fresh_route(str(device_id or ""))

    def _busy(self):
        """无参数；查消息层是否有语音回合在跑。查询失败按忙处理，避免打断。"""
        try:
            value = JsonHttpClient(self.message, timeout=2, limit=64 * 1024).request_json(
                "GET", "/v1/activity")
            return bool(value.get("busy"))
        except Exception:  # noqa: BLE001 —— 查不到就当忙，宁可少说一句
            return True

    def _deliver(self, request):
        """request 为投递请求；提交给消息层并把最终状态原样返回，失败抛 RuntimeError。"""
        try:
            value = JsonHttpClient(self.message, timeout=300, limit=2 * 1024 * 1024).request_json(
                "POST", "/v1/initiative", request)
        except Exception as error:  # noqa: BLE001
            raise RuntimeError("消息层投递失败：%s" % type(error).__name__)
        if not value.get("ok"):
            raise RuntimeError("消息层返回失败：" + str(value.get("error") or "")[:120])
        return value.get("value") or {}


