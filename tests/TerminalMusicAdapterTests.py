"""远程音乐适配测试：核对终端API设备路由、未知结果不重放与所属播放ID限制；不连接真实设备。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pluginService.plugins.music.client.RemoteMusicPlayback import RemoteMusicPlayback


class TerminalMusicAdapterTests(unittest.TestCase):
    """对主程序音乐编排和独立终端客户端的接口边界做隔离检查。"""

    def setUp(self):
        """无参数；创建临时状态目录并注入终端API替身。"""
        self.temp = tempfile.TemporaryDirectory()
        self.client = Mock()
        self.player = RemoteMusicPlayback(Path(self.temp.name), Mock(),
            {"target": "testDevice", "volume": 25}, client=self.client)

    def tearDown(self):
        """无参数；清理本测试产生的状态目录。"""
        self.temp.cleanup()

    def test_offline_does_not_fallback_or_retry(self):
        """无参数；终端离线不在服务器播放，也不重新提交。"""
        self.client.execute_command.return_value = {"ok": False, "pending": True, "requestId": "one"}
        with patch("subprocess.Popen") as popen:
            result = self.player.send_request({"action": "status"})
            self.assertTrue(result["pending"])
            self.assertEqual(result["requestId"], "one")
            self.client.execute_command.assert_called_once()
            popen.assert_not_called()

    def test_music_is_routed_as_typed_terminal_command(self):
        """无参数；中文曲名以JSON参数提交，设备ID准确，不再拼接SSH命令。"""
        self.client.execute_command.return_value = {"ok": True, "playing": True, "playbackId": "mine"}
        self.assertTrue(self.player.send_request({"action": "play", "song": {"name": "中文曲名"}})["ok"])
        args = self.client.execute_command.call_args
        self.assertEqual(args.args[0], "testDevice")
        self.assertEqual(args.args[1]["type"], "music")
        self.assertEqual(args.args[1]["params"]["song"]["name"], "中文曲名")
        self.assertTrue(args.args[1]["params"]["requestId"])
        self.assertEqual(args.kwargs["wait_seconds"], 35)

    def test_stop_requires_owned_playback(self):
        """无参数；没有所属播放ID时不停止别人的播放，有ID时必须传递。"""
        self.assertFalse(self.player.stop()["ok"])
        self.client.execute_command.assert_not_called()
        self.player.state["playbackId"] = "mine"
        self.client.execute_command.return_value = {"ok": True}
        self.player.stop()
        self.assertEqual(self.client.execute_command.call_args.args[1]["params"]["expectedPlaybackId"], "mine")

    def test_optional_bridge_missing_does_not_break_music_tools_loading(self):
        """无参数；未安装终端时仍可创建音乐编排，实际播放控制明确失败且不启动本机进程。"""
        player = RemoteMusicPlayback(Path(self.temp.name), Mock(), {})
        with patch("subprocess.Popen") as popen:
            result = player.status()
        self.assertFalse(result["ok"])
        self.assertIn("FileNotFoundError", result["error"])
        popen.assert_not_called()

    def test_default_target_uses_online_playback_capable_device(self):
        """无参数；自动路由只选在线且开放音乐播放的设备，排除服务器。"""
        player = RemoteMusicPlayback(Path(self.temp.name), Mock(), {}, client=self.client)
        self.client.execute_command.return_value = {"ok": True}
        with patch("pluginService.plugins.music.client.RemoteMusicPlayback.facts_client") as facts:
            facts.return_value.devices.return_value = {"devices": [
                {"id": "server", "online": True, "capabilities": ["music.play"]},
                {"id": "offline", "online": False, "capabilities": ["music.play"]},
                {"id": "registeredSpeaker", "online": True, "capabilities": ["music.play"]},
            ]}
            self.assertTrue(player.status()["ok"])
        self.client.request_json.assert_not_called()
        self.assertEqual(self.client.execute_command.call_args.args[0], "registeredSpeaker")

    def test_music_upload_uses_terminal_service(self):
        """音乐插件只提交已下载文件路径，不解析终端私有配置或整文件上传。"""
        path = Path(self.temp.name) / "runtime/kugou-downloads/fixture.mp3"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"audio")
        self.client.request_json.return_value = {"ok": True}
        remote = self.player._upload_only(path)
        self.assertIn("SynLoveMedia", remote)
        call = self.client.request_json.call_args
        self.assertEqual(call.args[:2], ("POST", "/v1/artifacts"))
        self.assertEqual(call.args[2]["source"], str(path.resolve()))

    def test_queue_navigation_and_refill_preserve_terminal_only_dispatch(self):
        """无参数；上下首和补页仍可用，队列的实际播放入口始终由终端适配器接管。"""
        with patch.object(self.player, "_play_current", side_effect=lambda: self.player.current()):
            self.assertEqual(self.player.play([{"name": "首曲"}], refill=lambda: [{"name": "次曲"}])["name"], "首曲")
            self.assertEqual(self.player.next()["name"], "次曲")
            self.assertEqual(self.player.prev()["name"], "首曲")

    def test_failed_replacement_preserves_owned_playback(self):
        """无参数；新曲解析失败时，仍可控制上一首所属的播放。"""
        self.player.state.update(queue=[{"name": "首曲"}], playbackId="owned")
        for error in (RuntimeError("HTTP 502"), None):
            with patch.object(self.player, "_play_current", side_effect=error,
                              return_value={"ok": False, "error": "没有播放地址"}):
                if error:
                    with self.assertRaisesRegex(RuntimeError, "HTTP 502"):
                        self.player.play([{"name": "次曲"}])
                else:
                    self.assertFalse(self.player.play([{"name": "次曲"}])["ok"])
            self.assertEqual(self.player.current()["name"], "首曲")
            self.assertEqual(self.player.state["playbackId"], "owned")

    def test_pending_replacement_never_restores_old_playback_id(self):
        """无参数；终端可能已收到新曲时，不将上一首标为当前播放。"""
        self.player.state.update(queue=[{"name": "首曲"}], playbackId="owned")
        with patch.object(self.player, "_play_current", return_value={"ok": False, "pending": True}):
            self.assertTrue(self.player.play([{"name": "次曲"}])["pending"])
        self.assertEqual(self.player.current()["name"], "次曲")
        self.assertEqual(self.player.state["playbackId"], "")
