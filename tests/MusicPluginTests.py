"""功能：验证音乐插件公共入口和动作边界。
实现：注入假音乐业务对象，不访问酷狗、不播放音频、不发送终端指令。
注册参数：无。
"""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from kernel.transport.HttpJson import JsonHttpClient
from pluginService.plugins.music.Plugin import Plugin
from pluginService.service.PluginService import PluginService
from pluginService.service.PluginHttpHandler import PluginHttpHandler
from pluginService.service.PluginMcpBridge import PluginMcpBridge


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

    def test_health_checks_upstream_without_initializing_playback(self):
        """用真实 HTTP 验证音乐探活、禁用状态和失败，无需初始化播放器。"""
        calls = []

        class Upstream(BaseHTTPRequestHandler):
            """复刻音乐服务首页。"""

            def do_GET(self):
                """记录访问后返回测试状态码。"""
                calls.append(self.path)
                self.send_response(self.server.upstream_status)
                self.end_headers()

        with tempfile.TemporaryDirectory() as folder, HTTPServer(("127.0.0.1", 0), Upstream) as upstream:
            plugin = Plugin(folder, config={"apiBase": f"http://127.0.0.1:{upstream.server_port}"})
            app = SimpleNamespace(plugin=lambda name: plugin if name == "music" else None)
            handler = partial(PluginHttpHandler, service=SimpleNamespace(app=app))
            with HTTPServer(("127.0.0.1", 0), handler) as server:
                threads = [threading.Thread(target=item.serve_forever) for item in (upstream, server)]
                for thread in threads:
                    thread.start()
                try:
                    client = JsonHttpClient(f"http://127.0.0.1:{server.server_port}")
                    for upstream_status, expected in ((200, 200), (503, 503)):
                        upstream.upstream_status = upstream_status
                        status, raw = client.request_response("GET", "/health/music", accept_errors=True)
                        self.assertEqual(status, expected)
                        self.assertEqual(json.loads(raw)["plugin"], "music")
                    plugin.service.overrides["enabled"] = False
                    status, _ = client.request_response("GET", "/health/music", accept_errors=True)
                    self.assertEqual(status, 503)
                    self.assertEqual(calls, ["/", "/"])
                    with self.assertRaisesRegex(RuntimeError, "酷狗音乐已禁用"):
                        plugin.handle("search", {"query": "fixture"})
                    self.assertIsNone(plugin.service.playback)
                finally:
                    for item in (upstream, server):
                        item.shutdown()
                    for thread in threads:
                        thread.join()

    def test_common_mcp_and_bridge_use_same_playback_instance(self):
        """无参数；真实回环 HTTP 验证公共 MCP 与插件桥共用播放实例。"""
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
            api.search.return_value = [song]
            player.play.return_value = {"ok": True, "song": song}
            player.status.return_value = {"ok": True, "song": song}
            music = service.app.plugin("music").service
            music.api, music.playback = api, player
            thread = threading.Thread(target=service.serve_forever, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 5
                while service.server is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(service.server)
                port = service.server.server_port
                client = JsonHttpClient(f"http://127.0.0.1:{port}", token=None)
                started = client.request_json("POST", "/mcp", {"jsonrpc": "2.0", "id": 5,
                    "method": "tools/call", "params": {"name": "music_play",
                                                    "arguments": {"query": "测试歌曲"}}})
                self.assertTrue(json.loads(started["result"]["content"][0]["text"])["ok"])
                player.set_paused.return_value = {"ok": False, "error": "播放器拒绝"}
                service_config = root / 'services.json'
                service_config.write_text(json.dumps({'version': 1, 'services': {
                    'plugins': {'baseURL': f'http://127.0.0.1:{port}', 'management': 'external',
                                'timeoutSeconds': 10}}}), encoding='utf-8')
                request = {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                           "params": {"name": "kugou_control", "arguments": {"action": "pause"}}}
                with patch.dict(os.environ, {'SYNLOVE_SERVICE_CONFIG': str(service_config)}):
                    bridge = PluginMcpBridge('kugou', root)
                    listed = bridge.handle({'jsonrpc': '2.0', 'id': 6, 'method': 'tools/list'})
                    self.assertTrue(all(row['name'].startswith('kugou_') for row in listed['result']['tools']))
                    searched = bridge.handle({'jsonrpc': '2.0', 'id': 8, 'method': 'tools/call',
                        'params': {'name': 'kugou_search', 'arguments': {'keyword': '测试歌曲'}}})
                    self.assertEqual(json.loads(searched['result']['content'][0]['text']), [song])
                    playlist = bridge.handle({'jsonrpc': '2.0', 'id': 9, 'method': 'tools/call',
                        'params': {'name': 'kugou_play_playlist',
                                   'arguments': {'playlist': '测试歌单'}}})
                    self.assertFalse(playlist['result'].get('isError', False), playlist)
                    reply = bridge.handle(request)
                self.assertTrue(reply["result"]["isError"], reply)
                self.assertEqual(player.play.call_count, 2)
                player.set_paused.assert_called_once_with(True)
            finally:
                if service.server:
                    service.server.shutdown()
                    service.server.server_close()
                thread.join(5)


if __name__ == "__main__":
    unittest.main()
