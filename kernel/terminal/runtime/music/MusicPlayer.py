"""本机音乐播放器：仅管理自己创建的 ffplay，通过进程句柄控制暂停、继续和停止。

注册参数：config 为本地配置；ffplay 为可执行文件，volume 默认35，allowedHosts为允许的音频域名。
不保存签名地址、不调用系统媒体键、不接触其他播放器；状态由此实例统一维护。
"""

import ctypes
import os
import hashlib
import json
import ipaddress
import re
import shutil
import socket
from pathlib import Path
import threading
import time
import uuid
from urllib.parse import urlsplit
from kernel.process.ProcessLaunch import spawn_piped


class MusicPlayer:
    """在交互用户会话内运行播放器，并提供可验证的播放进度。"""

    def __init__(self, config):
        """config 为播放器配置；初始化唯一进程、锁和有界幂等记录。"""
        self.config = config
        self.lock = threading.RLock()
        self.proc = None
        self.state = {"playing": False, "paused": False, "playbackId": "", "position": 0.0}
        self.seen = {}
        self.queue = []
        self.ffplay = self._resolve_ffplay(config)
        if not self.ffplay:
            raise ValueError("终端未找到内嵌播放器 bin/ffplay.exe，也未在 PATH 中找到 ffplay")

    @staticmethod
    def _resolve_ffplay(config):
        """config 为终端配置；优先随终端打包的 bin/ffplay.exe，其次配置路径，最后 PATH，保证每台终端都有播放器。"""
        from pathlib import Path
        root = Path(__file__).resolve().parents[4]
        candidates = []
        configured = str(config.get("ffplay") or "").strip()
        if configured:
            candidates.append(configured)
            if not os.path.isabs(configured):
                candidates.append(str(root / "bin" / configured))
        candidates.append(str(root / "bin" / "ffplay.exe"))
        candidates.append(shutil.which("ffplay") or "")
        for item in candidates:
            if item and os.path.isfile(item):
                return item
        return None

    def validate_url(self, url):
        """url 为服务器解析的音频地址；只接受允许域名的公网 HTTP/HTTPS 音频。"""
        if not isinstance(url, str) or len(url) > 16000 or any(ord(c) < 32 for c in url):
            raise ValueError("音频地址无效")
        item = urlsplit(url)
        host = (item.hostname or "").lower()
        allowed = self.config.get("allowedHosts") or ["kugou.com", "kugou.net", "kgimg.com"]
        if item.scheme not in ("http", "https") or item.username or item.password:
            raise ValueError("仅允许 HTTP/HTTPS 音频地址")
        if not any(host == suffix or host.endswith("." + suffix) for suffix in allowed):
            raise ValueError("音频域名未授权")
        addresses = socket.getaddrinfo(host, item.port or (443 if item.scheme == "https" else 80))
        if not addresses or any(not ipaddress.ip_address(row[4][0]).is_global for row in addresses):
            raise ValueError("音频域名必须解析到公网地址")

    def execute_request(self, data):
        """data 为带 action/requestId 的指令；串行执行，重复请求仅返回当前状态，不重复播放。"""
        action = data.get("action")
        if action == "status":
            return self.get_status()
        if action not in ("play", "play_file", "enqueue_file", "pause", "resume", "stop"):
            raise ValueError("不支持的音乐操作")
        key = data.get("requestId")
        if not isinstance(key, str) or not 1 <= len(key) <= 128:
            raise ValueError("写操作必须提供 requestId")
        with self.lock:
            digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()
            if key in self.seen:
                if self.seen[key][1] != digest:
                    return {"ok": False, "error": "requestId不能用于不同指令", "conflict": True}
                return {**self.get_status(), "duplicate": True,
                        "acceptedPlaybackId": self.seen[key][0]}
            expected = data.get("expectedPlaybackId")
            if expected and expected != self.state["playbackId"]:
                return {"ok": False, "error": "播放已被其他请求替换", "conflict": True}
            if action == "play":
                self.start_playback(data)
            elif action == "play_file":
                self.start_local_playback(data)
            elif action == "enqueue_file":
                self.enqueue_file(data)
            elif action == "stop":
                self.stop_playback()
            elif action in ("pause", "resume"):
                self.set_paused(action == "pause")
            self.seen[key] = (self.state["playbackId"], digest)
            if len(self.seen) > 256:
                self.seen.pop(next(iter(self.seen)))
            return self.get_status()

    def start_playback(self, data):
        """data 包含 url、可选 song 和 volume；验证通过后替换自己持有的播放器。"""
        self.validate_url(data.get("url"))
        volume = data.get("volume", self.config.get("volume", 35))
        if type(volume) is not int or not 0 <= volume <= 100:
            self._diag("raise volume 必须是0至100整数 path=%s kind=%s volume=%s" % (value, data.get("kind"), data.get("volume"))); raise ValueError("volume 必须是0至100整数")
        self.stop_playback()
        args = [self.ffplay, "-nodisp", "-autoexit", "-loglevel", "info", "-stats",
                "-protocol_whitelist", "http,https,tcp,tls,crypto",
                "-volume", str(volume), data["url"]]
        self.proc = spawn_piped(args)
        song = data.get("song") if isinstance(data.get("song"), dict) else {}
        self.state = {"playing": True, "paused": False, "playbackId": uuid.uuid4().hex,
                      "position": 0.0, "pid": self.proc.pid, "volume": volume,
                      "duration": duration, "kind": kind,
                      "song": {name: str(song.get(name, ""))[:160] for name in ("name", "artist")},
                      "startedAt": time.time(), "exitCode": None}
        threading.Thread(target=self.read_progress, args=(self.proc,), daemon=True).start()

    def enqueue_file(self, data):
        """data 包含 path/song/duration；只把 SynLoveMedia 音频追加到本地队列，当前曲结束后自动播。"""
        value = data.get("path")
        if not isinstance(value, str) or not value.strip():
            self._diag("raise 本地音频路径无效 path=%s kind=%s volume=%s" % (value, data.get("kind"), data.get("volume"))); raise ValueError("本地音频路径无效")
        root = Path(self.config.get("localMediaRoot") or r"C:\Users\Public\SynLoveMedia").resolve()
        target = Path(value).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            self._diag("raise 只允许播放 SynLoveMedia 目录下的音频 path=%s kind=%s volume=%s" % (value, data.get("kind"), data.get("volume"))); raise ValueError("只允许播放 SynLoveMedia 目录下的音频")
        if not target.is_file() or target.stat().st_size > 50 * 1024 * 1024:
            self._diag("raise 音频文件不存在或超过50MiB path=%s kind=%s volume=%s" % (value, data.get("kind"), data.get("volume"))); raise ValueError("音频文件不存在或超过50MiB")
        song = data.get("song") if isinstance(data.get("song"), dict) else {}
        if len(self.queue) >= 20:
            raise ValueError("本地队列已满")
        kind = str(data.get("kind") or "audio").lower()
        duration = int(data.get("duration") or (5 if kind == "image" else 0))
        self.queue.append({"path": str(target), "song": song, "kind": kind,
                           "duration": duration,
                           "volume": int(data.get("volume", self.config.get("volume", 35)))})
        self.state["queue"] = len(self.queue)
        # 空闲时入队立即开播，避免曲目结束后才到达的预取一直停在队列里
        alive = self.proc is not None and self.proc.poll() is None
        if not alive and self.queue:
            nxt = self.queue.pop(0)
            self.state["queue"] = len(self.queue)
            self.start_local_playback(nxt)
        return self.get_status()

    def _diag(self, message):
        """message为文本；写 runtime/logs/music-player.log，便于定位终端播放失败。"""
        try:
            root = Path(self.config.get("runtimeDir") or ".") / "logs"
            root.mkdir(parents=True, exist_ok=True)
            with open(root / "music-player.log", "a", encoding="utf-8") as handle:
                handle.write("%s %s\n" % (time.strftime("%H:%M:%S"), message))
        except Exception:
            pass

    def start_local_playback(self, data):
        """data 包含本地 path 与可选 volume/song；只播放 SynLoveMedia 目录下的音频文件。"""
        value = data.get("path")
        if not isinstance(value, str) or not value.strip():
            self._diag("raise 本地音频路径无效 path=%s kind=%s volume=%s" % (value, data.get("kind"), data.get("volume"))); raise ValueError("本地音频路径无效")
        root = Path(self.config.get("localMediaRoot") or r"C:\Users\Public\SynLoveMedia").resolve()
        target = Path(value).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            self._diag("raise 只允许播放 SynLoveMedia 目录下的音频 path=%s kind=%s volume=%s" % (value, data.get("kind"), data.get("volume"))); raise ValueError("只允许播放 SynLoveMedia 目录下的音频")
        if not target.is_file() or target.stat().st_size > 50 * 1024 * 1024:
            self._diag("raise 音频文件不存在或超过50MiB path=%s kind=%s volume=%s" % (value, data.get("kind"), data.get("volume"))); raise ValueError("音频文件不存在或超过50MiB")
        kind = str(data.get("kind") or "audio").lower()
        suffixes = {
            "audio": (".mp3", ".flac", ".m4a", ".aac", ".wav", ".ogg", ".opus"),
            "video": (".mp4", ".webm", ".mkv", ".mov", ".avi", ".m4v"),
            "image": (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"),
        }
        if kind not in suffixes or target.suffix.lower() not in suffixes[kind]:
            self._diag("raise 不支持的媒体类型或格式 path=%s kind=%s volume=%s" % (value, data.get("kind"), data.get("volume"))); raise ValueError("不支持的媒体类型或格式")
        duration = int(data.get("duration") or (5 if kind == "image" else 0))
        volume = data.get("volume", self.config.get("volume", 35))
        if type(volume) is not int or not 0 <= volume <= 100:
            self._diag("raise volume 必须是0至100整数 path=%s kind=%s volume=%s" % (value, data.get("kind"), data.get("volume"))); raise ValueError("volume 必须是0至100整数")
        self.stop_playback()
        args = [self.ffplay]
        if kind == "audio":
            args += ["-nodisp", "-autoexit"]
        elif kind == "image":
            args += ["-loop", "1", "-t", str(max(1, duration)), "-autoexit"]
        else:
            args += ["-autoexit"]
        args += ["-loglevel", "info", "-stats", "-volume", str(volume), str(target)]
        self.proc = spawn_piped(args)
        song = data.get("song") if isinstance(data.get("song"), dict) else {}
        self.state = {"playing": True, "paused": False, "playbackId": uuid.uuid4().hex,
                      "position": 0.0, "pid": self.proc.pid, "volume": volume,
                      "duration": duration, "kind": kind,
                      "song": {name: str(song.get(name, ""))[:160] for name in ("name", "artist")},
                      "startedAt": time.time(), "exitCode": None}
        threading.Thread(target=self.read_progress, args=(self.proc,), daemon=True).start()

    def read_progress(self, proc):
        """proc 为本实例播放器；解析 ffplay 时钟，持续排空 stderr，避免管道阻塞。"""
        buf = b""
        while True:
            byte = proc.stderr.read(1)
            if not byte:
                break
            if byte in (b"\r", b"\n"):
                match = re.match(rb"\s*(\d+(?:\.\d+)?)\s+(?:M-A|A-V|M-V)", buf)
                if match:
                    with self.lock:
                        if self.proc is proc:
                            self.state["position"] = float(match.group(1))
                buf = b""
            else:
                buf = (buf + byte)[-2048:]
        proc.stderr.close()
        code = proc.wait()
        with self.lock:
            if self.proc is proc:
                self.state.update(playing=False, paused=False, exitCode=code)
                if self.queue:
                    nxt = self.queue.pop(0)
                    self.state["queue"] = len(self.queue)
                    self.start_local_playback(nxt)

    def set_paused(self, paused):
        """paused 为目标暂停状态；重复暂停或继续不会反向切换。"""
        if not self.proc or self.proc.poll() is not None:
            raise ValueError("当前没有活动播放器")
        if self.state["paused"] == paused:
            return
        # 直接使用 Popen 持有的进程句柄，避免按 PID 操作误伤后来复用该 PID 的进程。
        call = ctypes.windll.ntdll.NtSuspendProcess if paused else ctypes.windll.ntdll.NtResumeProcess
        call.argtypes = [ctypes.c_void_p]
        call.restype = ctypes.c_long
        if call(int(self.proc._handle)) != 0:
            raise RuntimeError("播放器暂停或继续失败")
        self.state["paused"] = paused

    def stop_playback(self):
        """无参数；停止且回收本实例播放器，不通过 taskkill 扫描或删除其他进程。"""
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=5)
        self.state.update(playing=False, paused=False, stopped=True)

    def get_status(self):
        """无参数；返回进程存活、音频时钟及目标会话信息，不返回音频签名地址。"""
        with self.lock:
            alive = self.proc is not None and self.proc.poll() is None
            if self.proc is not None and not alive:
                self.state["exitCode"] = self.proc.returncode
                self.state["paused"] = False
            return {"ok": True, **self.state, "playing": alive,
                    "queue": len(self.queue), "duration": int(self.state.get("duration") or 0)}
