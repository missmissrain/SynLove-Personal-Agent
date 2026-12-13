"""功能：事实服务持有整栈在线结论、守护设置与受控启停请求。
实现：按统一目录探测 Harness 和微信注入口，失败达阈值后经 ProcessManager 启动；
     控制台只通过 Facts HTTP 读取与提交动作，不读写守护文件或启动进程。
注册参数：root 为项目根；catalog、manager、probe、clock 可注入，默认 30 秒探测一次。
"""
import json
import hashlib
import os
import threading
import time
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.storage.AtomicJson import AtomicJson
from kernel.transport.HttpJson import JsonHttpClient, split_url


class StackGuardian:
    """管理整栈健康与用户启停意图；不会操作其他业务数据。"""

    DEFAULTS = {"enabled": True, "interval_ms": 30000, "fail_threshold": 3,
                "cooldown_ms": 300000, "max_restarts_per_hour": 4, "wait_up_ms": 180000}

    def __init__(self, root, catalog=None, manager=None, probe=None, clock=None):
        """root 为项目根；catalog/manager/probe/clock 为隔离测试的依赖注入。"""
        self.root = Path(root)
        self.catalog = catalog or ServiceCatalog(root=self.root)
        self.manager = manager or ProcessManager(self.root)
        self.probe = probe or self._probe_http
        self.clock = clock or (lambda: time.time() * 1000)
        self.config_path = self.root / "config/heartbeat.json"
        self.pause_path = self.root / "runtime/guardian.pause"
        self.log_path = self.root / "runtime/facts/stackGuardian.log"
        self.config = {**self.DEFAULTS, **self._read_config()}
        self.targets = [self.catalog.get_service("core")["webURL"],
                        self.catalog.get_service("channels")["weixinAdminURL"]]
        for url in self.targets:
            if split_url(url).hostname not in ("127.0.0.1", "localhost", "::1"):
                raise ValueError("整栈守护只允许本机管理地址")
        self.state = {"last_probe_at": 0, "last_ok_at": 0, "last_source": "",
                      "consecutive_fails": 0, "detail": "尚未探活", "probe_results": [],
                      "restarting": False, "last_restart_at": 0, "last_restart_result": "",
                      "restart_history": [], "paused_reason": "", "ticks": 0, "page_pings": 0}
        self.recent = []
        self.deadline = 0
        self.last_start_request_at = 0
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.thread = None

    def _read_config(self):
        """无参数；读取既有守护配置，损坏时使用默认值并在保存时替换。"""
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _probe_http(url, timeout):
        """url 为统一目录地址、timeout 为秒；任何 HTTP 响应证明进程在线。"""
        try:
            status, _ = JsonHttpClient(timeout=timeout, limit=4096).request_response(
                "GET", url.rstrip("/") + "/", accept_errors=True)
            return True, "HTTP %d" % status
        except Exception as error:
            return False, type(error).__name__

    def _log(self, message):
        """message 为中文状态变化；写 Facts 所属日志并保留最近 40 行。"""
        line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        if self.log_path.is_file() and self.log_path.stat().st_size > 1048576:
            self.log_path.write_text("\n".join(self.log_path.read_text(encoding="utf-8").splitlines()[-300:]) + "\n",
                                     encoding="utf-8")
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        self.recent = (self.recent + [line])[-40:]

    def start(self):
        """无参数；启动独立巡检线程，重复调用不产生第二个守护者。"""
        with self.lock:
            if self.thread and self.thread.is_alive():
                return self
            self.stop_event.clear()
            self.thread = threading.Thread(target=self._loop, daemon=True, name="SynLoveStackGuardian")
            self.thread.start()
        return self

    def stop(self):
        """无参数；请求巡检线程退出，不停止任何业务进程。"""
        self.stop_event.set()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=2)

    def _loop(self):
        """无参数；先给服务 12 秒启动时间，再按配置持续巡检。"""
        if self.stop_event.wait(12):
            return
        while not self.stop_event.is_set():
            try:
                self.check_once("定时")
            except Exception as error:
                self._log("整栈探活异常：" + type(error).__name__)
            self.stop_event.wait(max(5000, int(self.config["interval_ms"])) / 1000)

    def _pause_marker(self):
        """无参数；读取共享暂停标记，损坏时拒绝自动启动。"""
        if not self.pause_path.is_file():
            return None
        try:
            marker = json.loads(self.pause_path.read_text(encoding="utf-8"))
            if float(marker.get("until", 0)) <= self.clock():
                self.pause_path.unlink(missing_ok=True)
                return None
            return marker
        except (OSError, ValueError, TypeError):
            return {"reason": "暂停标记损坏", "until": 0}

    def pause(self, reason, duration_ms, persist=True):
        """reason 为暂停原因、duration_ms 为时长；persist 决定是否写共享停机标记。"""
        with self.lock:
            if not isinstance(reason, str) or not reason or not 0 < duration_ms <= 315360000000:
                raise ValueError("守护暂停参数无效")
            self.state["paused_reason"] = reason[:120]
            self.state["consecutive_fails"] = 0
            self.pause_until = self.clock() + duration_ms
            if persist:
                self.pause_path.parent.mkdir(parents=True, exist_ok=True)
                AtomicJson.write(self.pause_path, {"reason": reason[:120], "until": self.pause_until,
                                                   "at": self.clock()})
            self._log("整栈守护已暂停：" + reason[:120])
            return self.snapshot()

    def resume(self):
        """无参数；解除内存与共享暂停标记，允许下一轮继续推断健康。"""
        with self.lock:
            self.pause_until = 0
            self.state["paused_reason"] = ""
            self.pause_path.unlink(missing_ok=True)
            self._log("整栈守护已恢复")
            return self.snapshot()

    def startup_state(self, mode, revision=None):
        """mode为snapshot/check/complete；revision为启动前摘要，原子保留启动期间的新停止。"""
        if mode not in ("snapshot", "check", "complete") or (mode != "snapshot" and
                (not isinstance(revision, str) or len(revision) != 64 or
                 any(char not in "0123456789abcdef" for char in revision))):
            raise ValueError("启动事实参数无效")
        with self.lock:
            paused = self.snapshot()["paused"]
            raw = self.pause_path.read_bytes() if self.pause_path.is_file() else b""
            token = hashlib.sha256(raw + b"\x00" + str(getattr(self, "pause_until", 0)).encode()).hexdigest()
            stopped = bool(mode != "snapshot" and paused and token != revision)
            completed = mode == "complete" and not stopped
            if completed and paused:
                self.resume()
            return {"ok": True, "revision": token, "paused": paused,
                    "stopped": stopped, "completed": completed}

    def set_config(self, patch):
        """patch 为启用开关及四项有界数字；保存到 Facts 持有的配置。"""
        limits = {"interval_ms": (5000, 3600000), "fail_threshold": (1, 20),
                  "cooldown_ms": (10000, 86400000), "max_restarts_per_hour": (1, 100)}
        with self.lock:
            if not isinstance(patch, dict) or set(patch) - ({"enabled"} | set(limits)):
                raise ValueError("未知守护设置")
            updated = dict(self.config)
            if "enabled" in patch:
                if not isinstance(patch["enabled"], bool):
                    raise ValueError("守护开关必须为布尔值")
                updated["enabled"] = patch["enabled"]
            for key, (low, high) in limits.items():
                if key in patch:
                    value = patch[key]
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                        raise ValueError("守护设置超出范围：" + key)
                    updated[key] = int(value)
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            AtomicJson.write(self.config_path, updated)
            self.config = updated
            self._log("整栈守护参数已更新")
            return self.snapshot()

    def snapshot(self):
        """无参数；返回与控制台守护卡片兼容的即时状态，不读其他服务数据库。"""
        with self.lock:
            marker = self._pause_marker()
            paused = (getattr(self, "pause_until", 0) > self.clock()) or marker is not None
            reason = self.state["paused_reason"] if getattr(self, "pause_until", 0) > self.clock() else \
                str((marker or {}).get("reason") or "")
            probes = [{"port": split_url(url).port, "name": name}
                      for url, name in zip(self.targets, ("harness", "注入口"))]
            return {"config": dict(self.config), **self.state, "paused": paused,
                    "paused_reason": reason, "pause_path": str(self.pause_path),
                    "recent": list(self.recent), "probes": probes}

    def note_page_ping(self):
        """无参数；统计前端在看守护卡片的次数，实际巡检持续由服务端线程执行。"""
        with self.lock:
            self.state["page_pings"] += 1
            self.state["last_source"] = "前端心跳"
            return self.snapshot()

    def check_once(self, source="手动"):
        """source 为巡检来源；真探测两个地址并按阈值决定是否启动恢复。"""
        with self.lock:
            now = self.clock()
            results = []
            for url, name in zip(self.targets, ("harness", "注入口")):
                up, detail = self.probe(url, 2.5)
                results.append({"port": split_url(url).port, "name": name,
                                "up": bool(up), "detail": str(detail)[:80]})
            self.state.update(last_probe_at=now, last_source=source, probe_results=results,
                              ticks=self.state["ticks"] + 1)
            down = [row for row in results if not row["up"]]
            if not down:
                if self.state["restarting"]:
                    self.state["last_restart_result"] = "重启成功（服务已就绪）"
                    self._log("整栈重启成功")
                self.state.update(consecutive_fails=0, last_ok_at=now, restarting=False,
                                  detail="在线（" + "、".join(row["detail"] for row in results) + "）")
                return self.snapshot()
            self.state["consecutive_fails"] += 1
            self.state["detail"] = "掉线：" + "、".join(row["name"] + " " + row["detail"] for row in down)
            if self.state["restarting"]:
                if now >= self.deadline:
                    self.state["restarting"] = False
                    self.state["last_restart_result"] = "重启等待超时，两个接口未全部就绪"
                    self._log(self.state["last_restart_result"])
                return self.snapshot()
            self._maybe_restart(now)
            return self.snapshot()

    def _maybe_restart(self, now):
        """now 为当前毫秒时间；检查暂停、冷却和一小时额度后启动一次恢复。"""
        if not self.config["enabled"] or self._pause_marker() or getattr(self, "pause_until", 0) > now:
            return
        if self.state["consecutive_fails"] < self.config["fail_threshold"]:
            return
        if now - self.state["last_restart_at"] < self.config["cooldown_ms"]:
            return
        history = [stamp for stamp in self.state["restart_history"] if now - stamp < 3600000]
        self.state["restart_history"] = history
        if len(history) >= self.config["max_restarts_per_hour"]:
            self.state["detail"] += "｜本小时自动重启已达上限"
            return
        script = self.root / "start_stack.py"
        if not script.is_file():
            self.state["last_restart_result"] = "启动脚本缺失"
            return
        try:
            self.manager.spawn(ProcessSpec("stack-guardian-auto-start",
                [os.sys.executable, str(script)], cwd=self.root,
                env={**os.environ, "PYTHONUTF8": "1"},
                log_path=self.root / "runtime/facts/stackGuardianStart.log"))
        except OSError as error:
            self.state["last_restart_result"] = "启动失败：" + type(error).__name__
            self._log(self.state["last_restart_result"])
            return
        self.state.update(restarting=True, last_restart_at=now, last_restart_result="等待就绪")
        self.state["restart_history"] = history + [now]
        self.deadline = now + self.config["wait_up_ms"]
        self._log("整栈自动启动已提交")

    def control(self, action, reason=""):
        """action 为启停或语义恢复操作，reason 为故障摘要；统一裁决暂停与冷却后派发。"""
        scripts = {"start": ("start_stack.py", ["--skip-login"]),
                   "restart": ("tools/RestartStack.py", ["--detach"]),
                   "stop": ("tools/stop_stack.py", []),
                   "quit": ("tools/stop_stack.py", ["--pause-seconds", "315360000", "--with-business"]),
                   "recover": ("start_stack.py", [])}
        if action not in scripts:
            raise ValueError("未知整栈操作")
        with self.lock:
            now = self.clock()
            if action == "recover":
                if not self.config["enabled"] or self._pause_marker() or getattr(self, "pause_until", 0) > now:
                    return {"ok": False, "note": "整栈守护已暂停"}
                if now - self.state["last_restart_at"] < 600000:
                    return {"ok": False, "note": "整栈恢复仍在冷却"}
                history = [stamp for stamp in self.state["restart_history"] if now - stamp < 3600000]
                if len(history) >= self.config["max_restarts_per_hour"]:
                    return {"ok": False, "note": "本小时恢复已达上限"}
            if action == "restart" and now - self.last_start_request_at < 90000:
                return {"ok": True, "note": "启动仍在进行，已合并重启请求"}
            script, args = scripts[action]
            target = self.root / script
            if not target.is_file():
                raise FileNotFoundError("整栈管理脚本缺失：" + script)
            original = self.pause_path.read_bytes() if self.pause_path.is_file() else None
            old_until = getattr(self, "pause_until", 0)
            old_reason = self.state["paused_reason"]
            try:
                if action == "start":
                    self.resume()
                elif action == "restart":
                    self.pause("手动重启", 300000, persist=True)
                elif action == "stop":
                    self.pause("手动停止", 86400000, persist=True)
                elif action == "quit":
                    self.pause("用户选择完整退出 SynLove", 315360000000, persist=True)
                child = self.manager.spawn(ProcessSpec("stack-manual-" + action,
                    [os.sys.executable, str(target), *args], cwd=self.root,
                    env={**os.environ, "PYTHONUTF8": "1"},
                    log_path=self.root / "runtime/facts/stackControl.log"))
            except Exception:
                self.pause_until = old_until
                self.state["paused_reason"] = old_reason
                if original is None:
                    self.pause_path.unlink(missing_ok=True)
                else:
                    self.pause_path.write_bytes(original)
                raise
            if action == "recover":
                self.state["last_restart_at"] = now
                self.state["restart_history"] = history + [now]
                self.state["last_restart_result"] = "语义恢复已提交"
            elif action not in ("stop", "quit"):
                self.last_start_request_at = now
            self._log("整栈管理命令已提交：" + action + " " + str(reason)[:120])
            return {"ok": True, "note": "已提交" + action + "，等待服务健康确认", "pid": child.pid}
