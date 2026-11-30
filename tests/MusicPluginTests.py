"""功能：验证音乐插件公共入口和动作边界。
实现：注入假音乐业务对象，不访问酷狗、不播放音频、不发送终端指令。
注册参数：无。
"""
import io
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from kernel.transport.HttpJson import JsonHttpClient
from pluginService.plugins.music.Plugin import Plugin
from pluginService.service.PluginService import PluginService
from plugins.music.kugou.mcp.kugouMcp import main as kugou_stdio


class MusicPluginTests(unittest.TestCase):
    """音乐插件隔离测试。"""

    def test_routes_registered_actions(self):
        """合法动作交给唯一音乐业务对象。"""
        class Fake:
            def __init__(self):
                self.calls = []

            def call(self, action, payload):
                self.calls.append((action, payload))
                return {"action": action}

        fake = Fake()
        plugin = Plugin(service=fake)
        self.assertEqual(plugin.handle("status", {}), {"action": "status"})
        self.assertEqual(fake.calls, [("status", {})])

    def test_rejects_unknown_action(self):
        """未登记动作必须在调用业务对象前失败。"""
        with self.assertRaises(ValueError):
            Plugin(service=SimpleNamespace()).handle("download", {})

    def test_legacy_http_and_stdio_use_same_playback_instance(self):
        """无参数；真实回环 HTTP 验证旧 stdio、旧 HTTP 与公共 MCP 共用播放实例。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = Path(__file__).resolve().parents[1] / "pluginService/plugins/music"
            dest = root / "pluginService/plugins/music"
            dest.mkdir(parents=True)
            for name in ("Plugin.py", "plugin.json"):
                shutil.copyfile(source / name, dest / name)
            config = root / "config/plugins.json"
            config.parent.mkdir()
            doc = {"plugins": [{"name": "music", "module": "plugins.music.MusicPlugin", "class": "MusicPlugin"}]}
            config.write_text(json.dumps(doc), encoding="utf-8")
            service = PluginService(root, port=0)
            api, player = Mock(), Mock()
            song = {"name": "测试歌曲", "artist": "测试歌手"}
            api.find_playlist.return_value = {"name": "测试歌单", "gcid": "test"}
            api.playlist_page.return_value = [song]
            player.play.return_value = {"ok": True, "song": song}
            player.status.return_value = {"ok": True, "song": song}
            service.registry.get("music").service.api = api
            service.registry.get("music").service.playback = player
            thread = threading.Thread(target=service.serve_forever, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while service.server is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(service.server)
                port = service.server.server_port
                config.write_text(json.dumps({**doc, "port": port}), encoding="utf-8")
                client = JsonHttpClient(f"http://127.0.0.1:{port}", token=None)
                self.assertTrue(client.request_json("POST", "/v1/plugins/music/play_playlist",
                                                    {"name": "测试歌单"})["value"]["ok"])
                player.set_paused.return_value = {"ok": False, "error": "播放器拒绝"}
                request = {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                           "params": {"name": "kugou_control", "arguments": {"action": "pause"}}}
                stream = io.StringIO()
                with patch("sys.stdin", io.StringIO(json.dumps(request) + "\n")), patch("sys.stdout", stream):
                    kugou_stdio(root)
                reply = json.loads(stream.getvalue())
                self.assertTrue(reply["result"]["isError"], reply)
                player.play.assert_called_once_with([song], 0)
                player.set_paused.assert_called_once_with(True)
            finally:
                if service.server:
                    service.server.shutdown()
                    service.server.server_close()
                thread.join(5)


if __name__ == "__main__":
    unittest.main()
