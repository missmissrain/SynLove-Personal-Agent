"""功能：主动服务的在场推理与监听刷新运行时。

注册参数 root 为主项目 Path、config 为在场推理配置；默认 12 秒采集一轮、30 秒刷新一次监听。
推理结论由 StateMonitor/ListeningRouteService 经 FactsClient 写入事实服务，不直接打开事实库。
"""
import json
import threading
import time
from pathlib import Path

from presenceState.StateMonitor import StateMonitor
from proactive.AudioRouteService import AudioRouteService
from proactive.ListeningRouteService import ListeningRouteService


class PresenceRuntime:
    """主动服务持有的在场采集与监听决策循环。"""

    def __init__(self, root, config=None):
        """root 为主项目 Path；config 为在场推理配置。"""
        self.root = Path(root)
        path = self.root / "config/presenceReasoning.json"
        self.config = dict(config if config is not None else
                           json.loads(path.read_text("utf-8-sig")) if path.is_file() else {})
        self.routes = AudioRouteService(self.root)
        self.presence = StateMonitor(self.root, self.routes, config=self.config)
        self.listening = ListeningRouteService(self.root, self.routes)
        self.listening.decision_provider = self.presence.decision
        self._stop = threading.Event()
        self._thread = None
        self._control = threading.RLock()

    def start(self):
        """无参数；启动采集与监听刷新，重复调用不会重复起线程。"""
        self.presence.start()
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="SynLoveListeningRefresh")
        self._thread.start()
        return self

    def stop(self):
        """无参数；停止刷新与采集线程。"""
        self._stop.set()
        with self._control:
            self.presence.stop()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join()

    def listening_request(self, body, with_presence=True):
        """body含监听动作；自动和手动共用锁/推理器，with_presence决定是否附带Facts结论。"""
        if not isinstance(body, dict) or body.get('action', 'status') not in ('status', 'start', 'stop', 'refresh'):
            raise ValueError('监听动作无效')
        with self._control:
            if self._stop.is_set():
                raise RuntimeError('监听运行时正在停止')
            value = self.listening.handle_request(body)
            return {**value, 'presence': self.listening.read_presence()} if with_presence else value

    def _loop(self):
        """无参数；按配置刷新监听目标，失败只记录不退出。"""
        while not self._stop.is_set():
            try:
                if self.routes.load_config().get("autoListeningMonitor", True):
                    self.listening_request({"action": "refresh"}, with_presence=False)
            except Exception as error:
                if self._stop.is_set():
                    break
                path = self.root / "runtime/logs/proactivePresenceLastError.json"
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps({"at": time.time(), "stage": "refreshListening",
                                                "errorType": type(error).__name__,
                                                "message": str(error)[:200]},
                                               ensure_ascii=False), "utf-8")
                except OSError:
                    pass
            self._stop.wait(30)
