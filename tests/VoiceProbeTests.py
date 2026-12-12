"""功能：验证语音探针的真实模型管理 HTTP、错误传播与临时音频清理。
实现：随机端口协议夹具和模型音频替身，不加载模型或播放声音。注册参数：无。
"""
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from services.ModelHub import ModelHub
from fixtures.ProbeHttpFixture import ProbeHttpFixture
from verification.Probes.VoiceProbe import VoiceProbe


class VoiceProbeTests(unittest.TestCase):
    """检查模型状态与往返生命周期。"""

    def create_server(self):
        """无参数；创建随机端口的模型管理接口并登记回收。"""
        server = ThreadingHTTPServer(("127.0.0.1", 0), ProbeHttpFixture)
        server.calls, server.status = [], 200
        server.rows = [{"service": name, "enabled": True, "serviceOnline": True, "loaded": False}
                       for name in ("tts", "asr")]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        return server

    def test_real_management_status_does_not_load_models(self):
        """无参数；标准检查只经模型管理接口，不直接访问子模型或读取运维 env。"""
        server = self.create_server()
        catalog = Mock()
        catalog.get_service.return_value = {"baseURL": "http://127.0.0.1:%d" % server.server_port}
        probe = VoiceProbe(".", None, {})
        with patch.object(probe, "_hub", return_value=ModelHub(registry=catalog)):
            results = probe.run()
        self.assertTrue(results[0].ok)
        self.assertTrue(results[1].skipped)
        self.assertEqual([path for path, _ in server.calls], ["/health", "/v1/gpu/status"])
        self.assertFalse(results[0].evidence["tts"]["loaded"])

    def test_missing_route_offline_and_disabled_do_not_pass(self):
        """无参数；404、服务未知与禁用的在线模型不误算就绪。"""
        server = self.create_server()
        catalog = Mock()
        catalog.get_service.return_value = {"baseURL": "http://127.0.0.1:%d" % server.server_port}
        probe = VoiceProbe(".", None, {})
        with patch.object(probe, "_hub", return_value=ModelHub(registry=catalog)):
            server.status = 404
            self.assertFalse(probe.run(only="voice-services")[0].ok)
            server.status = 200
            for row in server.rows:
                row["enabled"] = False
            self.assertFalse(probe.run(only="voice-services")[0].ok)

    def test_roundtrip_removes_unique_audio_on_success_and_failure(self):
        """无参数；两轮音频路径独立，识别成功及抛错后临时目录都被清理。"""
        paths = []
        hub = Mock()
        hub.client.return_value.synthesize.return_value = (b"a" * 3000, "wav")

        def transcribe(path, language):
            """path 为真实临时音频；language 为识别语言；第二轮模拟失败。"""
            self.assertEqual(language, "zh")
            self.assertEqual(Path(path).read_bytes(), b"a" * 3000)
            paths.append(path)
            if len(paths) == 2:
                raise RuntimeError("fixture failure")
            return {"text": "自检通过"}

        hub.client.return_value.transcribe.side_effect = transcribe
        probe = VoiceProbe(".", None, {}, deep=True)
        with patch.object(probe, "_hub", return_value=hub):
            self.assertTrue(probe.run(only="voice-roundtrip")[0].ok)
            self.assertFalse(probe.run(only="voice-roundtrip")[0].ok)
        self.assertEqual(len(set(paths)), 2)
        self.assertTrue(all(not Path(path).parent.exists() for path in paths))
        self.assertEqual([call.args for call in hub.ensure_service.call_args_list],
                         [("tts",), ("asr",), ("tts",), ("asr",)])
