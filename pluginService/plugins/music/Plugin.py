"""功能：音乐插件统一入口，收口搜索、播放、控制和歌单动作。
实现：复用现有 MusicPlugin 业务对象，公共 MCP 只负责声明和参数路由；实例按需创建。
注册参数：root 为项目根；service 可注入兼容业务对象用于隔离测试。
"""
from pathlib import Path


class Plugin:
    """音乐能力的插件服务入口。"""

    def __init__(self, root=None, service=None):
        """root 为项目根；service 为可选 MusicPlugin 替身。"""
        self.root = Path(root) if root else Path(__file__).resolve().parents[3]
        self.service = service

    def capabilities(self):
        """无参数；返回音乐能力名。"""
        return ["music"]

    def handle(self, action, payload):
        """action 为音乐动作；payload 为对应参数。"""
        if action not in {"search", "play", "control", "status", "playlists", "playlist_tracks", "play_playlist"}:
            raise ValueError("未知音乐动作：" + str(action))
        if self.service is None:
            from plugins.music.MusicPlugin import MusicPlugin
            self.service = MusicPlugin(self.root)
        return self.service.call(action, payload or {})
