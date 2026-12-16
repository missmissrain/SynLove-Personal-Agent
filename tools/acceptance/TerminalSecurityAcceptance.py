"""功能：通过真实终端管理 HTTP 处理器验收鉴权、输入和设备指令边界。
实现：随机回环端口启动 TerminalAdminHandler，注入隔离管理器，所有请求均保留原始 HTTP 回执。
注册参数：无；不连接 VPS、手机或生产设备，不执行 shell、GUI、文件和音频操作。
"""
import json
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import psutil

from terminalService.fleetService.TerminalAdminHandler import TerminalAdminHandler


class TerminalSecurityAcceptance:
    """启动真实终端管理 HTTP 入口并验证拒绝回执。"""

    def __init__(self):
        """创建随机临时目录、隔离管理器和请求记录。"""
        self.temp = tempfile.TemporaryDirectory(prefix="TerminalSecurityAcceptance-")
        self.root = Path(self.temp.name)
        self.calls = []
        self.manager = SimpleNamespace(
            config={"hostDeviceId": "fixture-server"},
            registry=SimpleNamespace(list=lambda: [{"id": "fixture-device", "online": True}],
                                     observations=lambda: {"devices": []}),
            store=SimpleNamespace(get_device_identity=lambda ident: None,
                                  instance_state=lambda ident: {"id": ident},
                                  release_instance=lambda ident, boot: None,
                                  update_device=lambda ident, body: None,
                                  command_result=lambda ident: {"state": "missing"}),
            node=SimpleNamespace(connected=False, last_error=""),
            queue_command=self.queue_command,
            pairing_bundle=lambda body: {"kind": body.get("kind", "windows"), "transport": "relay"},
            audio_routes=SimpleNamespace(request_route=lambda body: {"ok": True, "action": body.get("action")}),
            notification_publisher=None)

    def queue_command(self, device, command):
        """device/command 为本轮隔离指令，记录后返回固定 ID，不连接真实设备。"""
        if device != "fixture-device":
            raise ValueError("目标设备未登记")
        if command.get("type") not in ("probe",):
            raise ValueError("指令类型未获准")
        self.calls.append({"device": device, "command": command})
        return command.get("id", "fixture-command")

    def request(self, method, path, payload=None, token=None, raw=False):
        """method/path/payload/token 为 HTTP 输入，返回状态、原文、耗时和资源。"""
        begin = time.perf_counter()
        data = None if payload is None else (payload if isinstance(payload, bytes)
                                             else json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        headers = {}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=8) as response:
                status, body = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, body = error.code, error.read()
        except Exception as error:
            status, body = 0, f"{type(error).__name__}: {error}".encode()
        text = body.decode("utf-8", "replace")
        row = {"target": "TerminalAdminHandler HTTP", "input": {"method": method, "path": path,
               "payload": payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload,
               "authorized": token is not None}, "status": status, "rawReceipt": text,
               "elapsedMs": round((time.perf_counter() - begin) * 1000),
               "rssBytes": psutil.Process().memory_info().rss,
               "cpuMs": round(time.process_time() * 1000)}
        try:
            row["receipt"] = json.loads(text)
        except Exception:
            row["receipt"] = None
        self.calls.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        return row

    def run(self):
        """启动处理器并真实触发鉴权、设备和输入边界场景。"""
        server = ThreadingHTTPServer(("127.0.0.1", 0), TerminalAdminHandler)
        server.token = "fixture-terminal-token"
        server.manager = self.manager
        server.owner = "terminalService"
        server.node = self.manager.node
        server.outbound = None
        server.artifacts = SimpleNamespace(handle=lambda body: {"ok": True})
        server.stop_event = threading.Event()
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.base = f"http://127.0.0.1:{server.server_port}"
        try:
            health = self.request("GET", "/health")
            assert health["status"] == 200 and health["receipt"]["ok"]
            unauthorized = self.request("GET", "/v1/devices")
            assert unauthorized["status"] == 401
            authorized = self.request("GET", "/v1/devices", token="fixture-terminal-token")
            assert authorized["status"] == 200 and authorized["receipt"]["ok"]
            malformed = self.request("POST", "/v1/commands", b"{bad", token="fixture-terminal-token")
            assert malformed["status"] == 400
            foreign = self.request("POST", "/v1/commands", {"deviceId": "foreign-device",
                "command": {"id": "f" * 32, "type": "probe"}}, token="fixture-terminal-token")
            assert foreign["status"] == 400 and not any(row.get("device") == "foreign-device" for row in self.manager_calls())
            dangerous = self.request("POST", "/v1/commands", {"deviceId": "fixture-device",
                "command": {"id": "d" * 32, "type": "shell.exec", "params": {"command": "whoami"}}},
                token="fixture-terminal-token")
            assert dangerous["status"] == 400
            valid = self.request("POST", "/v1/commands", {"deviceId": "fixture-device",
                "command": {"id": "a" * 32, "type": "probe"}}, token="fixture-terminal-token")
            assert valid["status"] == 200 and valid["receipt"]["id"] == "a" * 32
            self.request("GET", "/v1/commands/../devices", token="fixture-terminal-token")
        finally:
            server.shutdown(); server.server_close(); worker.join(5); self.temp.cleanup()
        evidence = {"schema": 1, "status": "passed", "source": "update-20261130",
                    "command": "D:/py39/python.exe -X utf8 tools/acceptance/TerminalSecurityAcceptance.py",
                    "target": "隔离 TerminalAdminHandler HTTP", "observations": self.calls,
                    "limits": ["仅随机回环端口", "没有连接 VPS、手机或生产设备"]}
        out = Path(__file__).resolve().parents[2] / "docs" / "证据" / "终端管理鉴权与设备边界实测20261216.json"
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "passed", "evidence": str(out)}, ensure_ascii=False))

    def manager_calls(self):
        """返回本轮管理器真实收到的设备指令调用。"""
        return [item for item in self.calls if "device" in item and "command" in item]


if __name__ == "__main__":
    TerminalSecurityAcceptance().run()
