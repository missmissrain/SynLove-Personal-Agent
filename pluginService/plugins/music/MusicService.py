"""功能：酷狗音乐插件。把搜索、播放、控制、歌单能力包成统一动作。

注册参数 root 为主项目 Path、config 为可选配置；默认读 kugou/config/kugou.json 与
config/musicPlayback.json。API 与播放器首次调用时才创建，失败直接抛出原因。
"""
import json
from pathlib import Path

from kernel.transport.HttpJson import JsonHttpClient, split_url


class MusicService:
    """酷狗音乐的唯一调用出口。"""

    description = "酷狗音乐：搜索、播放、暂停/继续/切歌、歌单"

    def __init__(self, root, config=None):
        """root 为主项目 Path；config 为可选覆盖配置。"""
        self.root = Path(root)
        self.overrides = dict(config or {})
        self.api = None
        self.playback = None

    def actions(self):
        """无参数；返回动作目录。"""
        return [
            {"name": "search", "description": "按关键词搜歌",
             "args": {"query": "关键词", "limit": "可选，默认 10"}},
            {"name": "play", "description": "搜到第一首并播放",
             "args": {"query": "关键词"}},
            {"name": "control", "description": "播放控制",
             "args": {"action": "next|prev|pause|resume|stop"}},
            {"name": "status", "description": "当前播放状态", "args": {}},
            {"name": "playlists", "description": "登录用户的歌单", "args": {}},
            {"name": "playlist_tracks", "description": "歌单曲目",
             "args": {"name": "歌单名或 gcid", "limit": "可选，默认 30"}},
            {"name": "play_playlist", "description": "按歌单开始播放",
             "args": {"name": "歌单名或 gcid"}},
        ]

    def call(self, action, payload):
        """action 为动作名、payload 为参数；返回结构化结果。"""
        api, playback = self._ensure()
        if action == "search":
            query = str(payload.get("query") or "").strip()
            if not query:
                raise ValueError("search 需要 query")
            return api.search(query, int(payload.get("limit") or 10))
        if action == "play":
            query = str(payload.get("query") or "").strip()
            if not query:
                raise ValueError("play 需要 query")
            songs = api.search(query, 1)
            if not songs:
                raise RuntimeError("没有搜到：" + query)
            result = playback.play([songs[0]], 0)
            return {**result, "song": result.get("song") or songs[0], "status": playback.status()}
        if action == "control":
            name = str(payload.get("action") or "").strip()
            if name == "next":
                return playback.next()
            if name == "prev":
                return playback.prev()
            if name == "pause":
                return playback.set_paused(True)
            if name == "resume":
                return playback.set_paused(False)
            if name == "stop":
                return playback.stop()
            raise ValueError("control 只支持 next/prev/pause/resume/stop")
        if action == "status":
            return playback.status()
        if action == "playlists":
            return api.user_playlists()
        if action == "playlist_tracks":
            found = api.find_playlist(str(payload.get("name") or ""))
            if not found:
                raise RuntimeError("没有这个歌单：" + str(payload.get("name") or ""))
            gcid, name = found["gcid"], found["name"]
            return {"playlist": name, "songs": api.playlist_page(
                gcid, 1, int(payload.get("limit") or 30))}
        if action == "play_playlist":
            found = api.find_playlist(str(payload.get("name") or ""))
            if not found:
                raise RuntimeError("没有这个歌单：" + str(payload.get("name") or ""))
            gcid, name = found["gcid"], found["name"]
            limit = max(1, min(int(payload.get("limit") or 30), 30))
            songs = api.playlist_page(gcid, 1, limit)
            if not songs:
                raise RuntimeError("歌单里没有取到歌曲：" + name)
            result = playback.play(songs, 0)
            return {**result, "playlist": name, "song": result.get("song") or songs[0],
                    "status": playback.status()}
        raise KeyError("未知动作：" + action)

    def _config(self):
        """无参数；读取部署配置并应用插件覆盖项。"""
        path = self.root / "plugins/music/kugou/config/kugou.json"
        config = json.loads(path.read_text("utf-8-sig")) if path.is_file() else None
        return {**(config or {}), **self.overrides} if config is not None or self.overrides else None

    def health(self):
        """无参数；检查配置启用状态和 HTTP 首页，不启动播放器。"""
        config = self._config()
        if config is None or config.get("enabled") is False:
            return False
        base = config.get("apiBase") or "http://127.0.0.1:3001"
        url = split_url(base)
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.query or url.fragment:
            return False
        status, _ = JsonHttpClient(base, timeout=1.5).request_response("GET", "", accept_errors=True)
        return 200 <= status < 300

    def _ensure(self):
        """无参数；按需创建酷狗 API 与远控播放器。"""
        if self.api is None or self.playback is None:
            from pluginService.plugins.music.client.KugouApi import KugouApi
            from pluginService.plugins.music.client.RemoteMusicPlayback import RemoteMusicPlayback
            config = self._config() or {}
            if config.get("enabled") is False:
                raise RuntimeError("酷狗音乐已禁用")
            api = KugouApi(self.root, config)
            playback_path = self.root / "config" / "musicPlayback.json"
            playback_config = (json.loads(playback_path.read_text("utf-8-sig"))
                               if playback_path.is_file() else {})
            self.api = api
            self.playback = RemoteMusicPlayback(self.root, api, playback_config)
        return self.api, self.playback
