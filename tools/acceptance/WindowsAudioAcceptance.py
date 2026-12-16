"""功能：对隔离 Terminal 和 Facts 执行 Windows 真机静音播放。
实现：统一网关实际提交 begin/write/play，登记客户端实际设备回执。
注册参数：无。只触达本机默认播放设备，无生产数据修改。
"""
from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import socket
import tempfile
import threading
import time
import uuid
import wave

import psutil
from facts.DeviceFactStore import DeviceFactStore
from facts.FactsClient import FactsClient
from facts.FactsService import FactsService
from kernel.terminal.AudioPlaybackClient import AudioPlaybackClient
from kernel.terminal.TerminalApiClient import TerminalApiClient
from kernel.terminal.TerminalGateway import TerminalGateway
from terminalService.fleetService.DeviceStore import DeviceStore
from terminalService.TerminalRuntime import TerminalRuntime


class WindowsAudioAcceptance:
    """验证 Windows 原生播放，通过正常终端指令而不是直接调用播放器。"""

    def run(self):
        """无参数，创建隔离运行目录与原生 Windows 设备，投送一段静音。"""
        with ExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="WindowsAudio-")))
            key = secrets.token_hex(32)
            device = "audioAcceptanceHost"
            ports = {}
            for name in ("terminal", "facts"):
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    ports[name] = listener.getsockname()[1]
            urls = {name: f"http://127.0.0.1:{port}" for name, port in ports.items()}
            services = {name: {"management": "external",
                "baseURL": url + ("/v1" if name == "facts" else "")} for name, url in urls.items()}
            services["channels"] = {"management": "external",
                "baseURL": "http://127.0.0.1:1/v1", "voiceBaseURL": "http://127.0.0.1:1"}
            settings = root / "config"
            for name, value in {
                "serviceConfig.json": {"version": 1, "services": services},
                "terminalConnection.json": {"adminURL": urls["terminal"], "adminToken": key, "repositoryRoot": "."},
                "terminal/ServerConfig.json": {"adminPort": ports["terminal"], "adminToken": key,
                    "relayURL": "http://127.0.0.1:1", "relayToken": key, "hostDeviceId": device,
                    "hostShellEnabled": False, "runtimeDir": "runtime/terminal", "keyPath": "runtime/identity.pem"},
            }.items():
                path = settings / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value), encoding="utf-8")
            os.environ["SYNLOVE_SERVICE_CONFIG"] = str(settings / "serviceConfig.json")
            db = root / "runtime/terminal/devices.sqlite"
            db.parent.mkdir(parents=True)
            store = DeviceStore(db)
            try:
                store.reserve_device({"deviceId": device, "name": "Audio Acceptance",
                    "kind": "windows", "transport": "direct"})
            finally:
                store.close()
            api = TerminalApiClient(settings / "terminalConnection.json")
            facts = FactsService(root, port=ports["facts"],
                device_store=DeviceFactStore(root / "runtime/facts/devices.sqlite"),
                devices=lambda: api.request_json("GET", "/v1/device-observations"))
            terminal = TerminalRuntime(root)
            stack.callback(terminal.close_runtime)
            assert terminal.start_runtime()
            worker = threading.Thread(target=facts.serve_forever, daemon=True)
            worker.start()
            deadline = time.monotonic() + 5
            while facts.server is None and worker.is_alive() and time.monotonic() < deadline:
                time.sleep(.01)
            assert facts.server
            stack.callback(worker.join, 5)
            stack.callback(facts.server.shutdown)
            facts.refresh_devices()
            status = FactsClient(urls["facts"]).devices()
            assert any(row["id"] == device and row["online"] and "audio.playback" in row["capabilities"]
                for row in status["devices"])
            self.play(api, TerminalGateway(root, client=api), root, device)

    def play(self, api, gateway, root, device):
        """api/gateway 为真实终端管理入口，root 为隔离根，device 为固定的本机设备。"""
        wav = io.BytesIO()
        with wave.open(wav, "wb") as pcm:
            pcm.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            pcm.writeframes(bytes(8000))
        raw = wav.getvalue()
        ident = uuid.uuid4().hex
        start, cpu = time.monotonic(), time.process_time()
        response, error = None, None
        try:
            response = AudioPlaybackClient(root, gateway).play_audio(device, ident, raw,
                         time.time() + 30, guard=lambda: True)
        except (RuntimeError, OSError) as exc:
            error = str(exc)
        commands = {}
        for action, offset in (("begin", ""), ("write", "0"), ("play", "")):
            key = uuid.uuid5(uuid.NAMESPACE_URL, f"synlove-audio:{ident}:{action}:{offset}").hex
            value = api.request_json("GET", "/v1/commands/" + key)
            commands[action] = {"id": key, "state": value.get("state"), "result": value.get("result")}
        print(json.dumps(dict(target=device, route="Windows 默认播放设备", native="winsound.PlaySound",
            input=dict(id=ident, frames=4000, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest()),
            receipt=response, error=error, commands=commands, ms=round((time.monotonic()-start)*1000),
            cpuMs=round((time.process_time()-cpu)*1000), rssBytes=psutil.Process().memory_info().rss),
            ensure_ascii=False), flush=True)
        assert response and response["remotePlaybackCompleted"]
        assert commands["play"]["result"] == {"ok": True, "state": "played", "durationMillis": 250}


if __name__ == "__main__":
    WindowsAudioAcceptance().run()
