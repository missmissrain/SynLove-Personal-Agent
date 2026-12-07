"""功能：音乐插件统一入口，收口搜索、播放、控制和歌单动作。
实现：新旧动作使用同一服务实例，公共 MCP 声明参数，业务对象按需装配。
注册参数：root 为项目根；service 可注入兼容业务对象用于隔离测试。
"""
from pathlib import Path
from threading import RLock

from pluginService.plugins.music.MusicService import MusicService


class Plugin:
    """音乐能力的插件服务入口。"""

    description = MusicService.description

    def __init__(self, root=None, service=None, config=None):
        """root 为项目根；service 为可选替身；config 覆盖部署配置。"""
        self.root = Path(root) if root else Path(__file__).resolve().parents[3]
        self.service = service or MusicService(self.root, config)
        self.lock = RLock()

    def capabilities(self):
        """无参数；返回音乐能力名。"""
        return ["music"]

    def handle(self, action, payload):
        """action 为音乐动作；payload 为对应参数。"""
        with self.lock:
            if action.startswith("kugou_"):
                from pluginService.plugins.music.KugouTools import KugouTools
                return KugouTools(self.root, self.service).handle(action, payload or {})
            return self.call(action, payload)

    def call(self, action, payload):
        """action/payload 为旧 HTTP 接口动作与参数；复用同一实例和播放状态。"""
        with self.lock:
            if action not in {"search", "play", "control", "status", "playlists", "playlist_tracks", "play_playlist"}:
                raise ValueError("未知音乐动作：" + str(action))
            return self.service.call(action, payload or {})

    def health(self):
        """无参数；只探测音乐 API 可达性。"""
        return self.service.health()

    def actions(self):
        """无参数；返回旧 HTTP 目录的动作。"""
        return self.service.actions()
