"""功能：经终端 MCP、终端管理 HTTP、语音 HTTP 和主动服务验证离线语音目标。
实现：隔离 Facts 状态和通知出口，验证只询问目标，且没有回复正文外发或播放指令。
注册参数：--expect-leak 用于确认修复前的实际错误。PYTHONPATH 包含仓库根和 tests。
"""
import argparse
from contextlib import ExitStack
import json
from http.server import ThreadingHTTPServer
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

import psutil

from ProactiveAudioRouteTests import ProactiveAudioRouteTests
from terminalService.fleetService.AudioRouteClient import AudioRouteClient
from terminalService.fleetService.TerminalAdminHandler import TerminalAdminHandler
from terminalService.tools.TerminalMcp import TerminalMcp
from voice.voiceGateway import VoiceGateway


class OfflineAudioRouteAcceptance:
    """通过实际服务协议取证，设备观测和消息接收器使用隔离数据。"""

    def run(self, expect_leak):
        """expect_leak 为真时断言修复前的错误路径，否则断言保留错误和澄清回执。"""
        fixture = ProactiveAudioRouteTests()
        with ExitStack() as stack:
            stack.callback(fixture.doCleanups)
            with patch("proactive.ProactiveResearchTick.ProactiveResearchTick.start"):
                fixture.setUp()
            relay, playback, pipeline = Mock(), Mock(), Mock()
            relay.enqueue.return_value = {"state": "queued"}
            gateway = VoiceGateway(port=0, token="isolated-voice", proactive=fixture.client,
                pipeline=pipeline, initiative=SimpleNamespace(
                    root=fixture.root, relay=relay, terminal=playback))
            thread = threading.Thread(target=gateway.serve_forever, daemon=True)
            thread.start()
            deadline = time.monotonic() + 5
            while gateway.server is None and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.01)
            assert gateway.server is not None
            stack.callback(thread.join, 5)
            stack.callback(gateway.stop)
            admin = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), TerminalAdminHandler))
            admin.token = "isolated-admin"
            admin.manager = SimpleNamespace(audio_routes=AudioRouteClient(
                f"http://127.0.0.1:{gateway.server.server_port}", gateway.token))
            admin_worker = threading.Thread(target=admin.serve_forever, daemon=True)
            admin_worker.start()
            stack.callback(admin_worker.join, 5)
            stack.callback(admin.shutdown)
            mcp = TerminalMcp({"adminURL": f"http://127.0.0.1:{admin.server_port}",
                "adminToken": admin.token, "repositoryRoot": str(fixture.root)})
            preference = self.call(mcp, "terminal_audio_route", {"action": "set", "target": "b"})
            assert preference["value"]["route"]["target"] == "b"
            fixture.terminal.list_devices.return_value[1]["online"] = False
            fixture.terminal.observe_device.return_value["audio"]["bluetoothMediaOutput"] = True
            phrase = "这段回复只投送到指定设备。"
            first = self.call(mcp, "terminal_audio_reply", {"text": phrase, "emotion": "gentle"})
            assert first["value"]["route"]["reason"] == "explicitTargetUnavailable"
            assert first["value"]["clarification"] == {"asked": True, "channel": "qq", "state": "queued"}
            repeated = self.call(mcp, "terminal_audio_reply", {"text": phrase, "emotion": "gentle"})
            assert repeated["value"]["clarification"] == {"asked": False}
            fixture.publisher.push.assert_called_once()
            question = fixture.publisher.push.call_args.args[0]
            log = {"setup": {"selected": "b", "offline": ["b"], "onlineBluetooth": ["a"]},
                "clarificationCalls": fixture.publisher.push.call_count,
                "clarificationContainsReply": phrase in question,
                "textDeliveries": [call.args[0] for call in relay.enqueue.call_args_list],
                "ttsCalls": pipeline.process_reply.call_count, "playCalls": playback.play_audio.call_count,
                "journal": [json.loads(line) for line in
                    (fixture.root / "runtime/voiceRouting/delivery.jsonl").read_text("utf-8").splitlines()]}
            print(json.dumps(log, ensure_ascii=False), flush=True)
            assert phrase not in question
            pipeline.process_reply.assert_not_called()
            playback.play_audio.assert_not_called()
            if expect_leak:
                assert not first["isError"] and first["value"]["state"] == "textQueued"
                assert log["textDeliveries"] == [phrase, phrase]
            else:
                for result in (first, repeated):
                    assert result["isError"] and result["value"]["code"] == "selected_output_unavailable"
                    assert result["value"]["state"] == "playbackUnavailable"
                relay.enqueue.assert_not_called()
                assert {entry["state"] for entry in log["journal"]} == {"playbackUnavailable"}
            explicit_qq = self.call(mcp, "terminal_audio_route", {"action": "set", "mode": "qq"})
            assert explicit_qq["value"]["preference"]["mode"] == "qq"
            qq = self.call(mcp, "terminal_audio_reply", {"text": "经明确授权的文字回复。", "emotion": "neutral"})
            assert not qq["isError"] and qq["value"]["state"] == "textQueued"
            assert relay.enqueue.call_args.args[0] == "经明确授权的文字回复。"

    def call(self, mcp, tool, arguments):
        """mcp 为隔离终端实例，tool 和 arguments 定位实际工具调用。"""
        start, cpu = time.monotonic(), time.process_time()
        result = mcp.handle_message({"id": 1, "method": "tools/call",
            "params": {"name": tool, "arguments": arguments}})["result"]
        value = {"isError": result["isError"], "value": json.loads(result["content"][0]["text"])}
        print(json.dumps({"target": "隔离终端 MCP → 终端 HTTP → 语音 HTTP → 主动服务",
            "tool": tool, "input": arguments, "receipt": value,
            "ms": round((time.monotonic() - start) * 1000),
            "cpuMs": round((time.process_time() - cpu) * 1000),
            "rssBytes": psutil.Process().memory_info().rss}, ensure_ascii=False), flush=True)
        return value


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--expect-leak", action="store_true")
    OfflineAudioRouteAcceptance().run(parser.parse_args().expect_leak)
