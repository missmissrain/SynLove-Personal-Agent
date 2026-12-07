"""功能：将既有酷狗工具参数和回执转为公共插件调用。
实现：共用常驻音乐服务及其播放队列，保留下载与登录工具。
注册参数：root 为项目根；service 为所属 MusicService。
"""

import os
import re
import sys
import time
import uuid

from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.transport.HttpJson import JsonHttpClient


class KugouTools:
    """适配既有工具名称和参数。"""

    def __init__(self, root, service):
        """root 为项目根；service 负责 API 和播放状态。"""
        self.root, self.service = root, service

    def handle(self, action, args):
        """action 为旧工具名；args 为清单校验后的参数。"""
        if action == "kugou_fetch":
            return self.fetch(args)
        if action == "kugou_login":
            return self.login()
        name = action.removeprefix("kugou_")
        if name == "search":
            args = {**args, "query": args["keyword"]}
        elif name in ("playlist_tracks", "play_playlist"):
            args = {**args, "name": args["playlist"]}
            if name == "playlist_tracks":
                args["limit"] = min(30, max(1, args.get("limit") or 20))
        elif name == "control" and args["action"] == "play":
            args = {**args, "action": "resume"}
        result = self.service.call(name, args)
        if name == "status":
            api, _ = self.service._ensure()
            status = api.status()
            return {**result, "kugou": {"server": status["server"], "auth": status["auth"]}}
        return result

    def fetch(self, args):
        """args 含曲名、候选数量和音质；下载单曲并返回本机文件元数据。"""
        api, _ = self.service._ensure()
        query = args["query"].strip()
        if not query:
            raise ValueError("query 不能为空")
        songs = api.search(query, args.get("limit") or 1)
        if not songs:
            raise RuntimeError("没搜到这首歌")
        song = songs[0]
        resolved = api.song_url(song.get("hash"), song.get("album_id"), song.get("album_audio_id"),
                                args.get("quality") or "128")
        urls = resolved.get("urls") or []
        if not resolved.get("ok") or not urls or not urls[0]:
            raise RuntimeError(resolved.get("error") or "没有可下载的音频地址")
        ext = str(resolved.get("ext") or "mp3").lower()
        ext = ext if re.fullmatch(r"[a-z0-9]{1,8}", ext) else "mp3"
        key = str(song.get("hash") or "")
        key = key if re.fullmatch(r"[a-fA-F0-9]{32,64}", key) else uuid.uuid4().hex
        data = JsonHttpClient(timeout=90, limit=50 * 1024 * 1024, proxy=True, redirect=True,
                              token=None, headers={"User-Agent": "Mozilla/5.0"}).request_bytes(
                                  "GET", urls[0], message="音频超过50MiB", safe_errors=True)
        target = self.root / "runtime/kugou-downloads" / (key + "." + ext)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return {"ok": True, "song": song, "path": str(target), "format": ext, "bytes": len(data)}

    def login(self):
        """无参数；启动登录助手并返回本次生成的二维码位置。"""
        qr = self.root / "runtime/kugou-login-qr.png"
        qr.unlink(missing_ok=True)
        script = self.root / "pluginService/plugins/music/tools/KugouLogin.py"
        child = ProcessManager(self.root).spawn(ProcessSpec("kugou-login", [sys.executable, str(script), "--qr"],
            env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}))
        for _ in range(20):
            if qr.is_file() and qr.stat().st_size:
                return f"二维码已生成：{qr}\n用酷狗 App 扫码并确认。"
            if child.poll() is not None:
                break
            time.sleep(0.5)
        raise RuntimeError("二维码生成失败或超时")
