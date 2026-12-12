"""功能：保存桌面开屏视频的窗口状态和轮换顺序。
实现：Facts 独占持久状态；同一桌面会话重复显示不推进轮换，隐藏满一小时才重播。
注册参数：root 为项目根；idle_ms 为重播间隔，默认 3600000 毫秒。
"""
import json
import threading
import time
from pathlib import Path

from kernel.storage.AtomicJson import AtomicJson


class DesktopOpeningState:
    """桌面开屏状态的唯一持久仓储与决策入口。"""

    SOURCES = ("/assets/Opening.mp4", "/assets/Opening2.mp4", "/assets/Opening3.mp4")

    def __init__(self, root, idle_ms=3600000):
        """root 为项目根；idle_ms 为托盘恢复后允许重播的间隔。"""
        self.path = Path(root) / "runtime/facts/desktopOpeningState.json"
        self.idle_ms = idle_ms
        self.lock = threading.RLock()
        self.session = ""
        self.active = False
        self.decision = {"requestId": 0, "play": False}

    def _read(self):
        """无参数；读取上一窗口的时间与轮换序号，文件损坏时显式失败。"""
        try:
            value = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {"next": 0, "inactiveAt": 0, "shownAt": 0, "requestId": 0}
        if not isinstance(value, dict) or type(value.get("next")) is not int or not 0 <= value["next"] < 3:
            raise ValueError("开屏状态文件无效")
        for key in ("inactiveAt", "shownAt"):
            if value.get(key) is not None and (type(value[key]) not in (int, float) or value[key] < 0):
                raise ValueError("开屏时间状态无效")
        if type(value.get("requestId", 0)) is not int or value.get("requestId", 0) < 0:
            raise ValueError("开屏请求编号无效")
        return value

    def open(self, session, now=None):
        """session 为桌面进程标识；now 为可选毫秒时钟，返回本次播放决定。"""
        if not isinstance(session, str) or not 1 <= len(session) <= 128:
            raise ValueError("桌面会话标识无效")
        with self.lock:
            if self.active and self.session == session:
                return self.decision
            stamp = int(time.time() * 1000) if now is None else int(now)
            state = self._read()
            same = self.session == session
            inactive = state.get("inactiveAt") or state.get("shownAt") or 0
            play = not same or not inactive or stamp - inactive >= self.idle_ms
            next_index = state["next"]
            request_id = state.get("requestId", 0) + 1
            decision = {"requestId": request_id, "play": play}
            if play:
                decision["source"] = self.SOURCES[next_index]
                next_index = (next_index + 1) % len(self.SOURCES)
            updated = {"shownAt": stamp, "inactiveAt": None, "next": next_index,
                       "requestId": request_id}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            AtomicJson.write(self.path, updated)
            self.session, self.active, self.decision = session, True, decision
            return decision

    def inactive(self, session, now=None):
        """session 为桌面进程标识；now 为可选毫秒时钟，记录最早离开时间。"""
        if not isinstance(session, str) or not 1 <= len(session) <= 128:
            raise ValueError("桌面会话标识无效")
        with self.lock:
            if self.session != session or not self.active:
                return {"ok": True, "changed": False}
            stamp = int(time.time() * 1000) if now is None else int(now)
            state = self._read()
            state["inactiveAt"] = stamp
            AtomicJson.write(self.path, state)
            self.active = False
            return {"ok": True, "changed": True}
