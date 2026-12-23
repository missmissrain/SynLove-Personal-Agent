"""功能：在已隔离的服务器源码目录启动七类业务宿主及控制台，检查同时存活和回收。
实现：使用实际CLI入口、公共进程管理与HTTP，所有端口随机，配置改动结束后恢复；不接真实QQ或模型。
注册参数：root为refactor-acceptance目录内主仓，不接受生产根；仅为宿主冒烟，不代替模型和安卓实机验收。
"""
import argparse
import json
import os
import re
import socket
import sys
import time
import uuid
from http.cookies import SimpleCookie
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.transport.HttpJson import JsonHttpClient
from kernel.transport.BinaryHttpClient import BinaryHttpClient
from kernel.registry.ServiceCatalog import ServiceCatalog
from coreService.CoreRuntimeRegistration import CoreRuntimeRegistration
from coreService.CoreReadiness import CoreReadiness
from channels.ChannelBootstrap import ChannelBootstrap
from facts.FactsClient import FactsClient
from kernel.transport.HttpJson import encode_json


class StackHostAcceptance:
    """拥有测试子进程和测试配置的生命周期，停止仅作用于本轮受管进程。"""

    def __init__(self, root):
        """root为明确隔离主仓；拒绝在其他目录执行。"""
        self.root = Path(root).resolve()
        if not self.root.parent.name.startswith("refactor-acceptance-"):
            raise ValueError("只允许新隔离验收目录")
        # 每轮独占身份、数据库和进程目录，重复验收不得复用上轮已配对设备。
        self.out = self.root.parent / "StackCoreHostAcceptance20261213" / uuid.uuid4().hex
        self.out.mkdir(parents=True, exist_ok=False)
        self.manager = ProcessManager(self.root, self.out)
        self.files = {}
        self.names = []
        self.urls = {}
        self.env = dict(os.environ)
        # 直接以脚本路径启动 Plugins 时，显式保留隔离主仓根以解析 pluginService 包。
        self.env["PYTHONPATH"] = str(self.root)

    def is_ready(self, name, client):
        """name为服务名；Harness使用本轮CLI生成的访问令牌，仅在内存使用且不输出。"""
        if name != "harness":
            return client.request_json("GET", "/health").get("ok") is True
        log = self.out / "harness.log"
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        tokens = re.findall(re.escape(self.urls[name]) + r"/\?token=([A-Za-z0-9_-]+)", text)
        if not tokens:
            return False
        # 认证请求与Cookie响应均经公共HTTP层，工具只解析标准Cookie，不自行构造传输器。
        with BinaryHttpClient(self.urls[name], timeout=1).open_response(
                "/?token=" + tokens[-1], accept_errors=True) as response:
            jar = SimpleCookie()
            for value in response.headers.get_all("Set-Cookie", []):
                jar.load(value)
            if response.status == 200:
                return True
            cookie = "; ".join(key + "=" + value.value for key, value in jar.items())
        return client.request_response("GET", "/", headers={"Cookie": cookie},
                                       limit=1024 * 1024, accept_errors=True)[0] == 200

    def write_config(self, path, value):
        """path为隔离配置路径；先保存原字节再写测试配置，结束时恢复。"""
        path = Path(path)
        if path not in self.files:
            self.files[path] = path.read_bytes() if path.exists() else None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def allocate_url(self, name):
        """name为本轮服务名；申请回环随机端口，不复用线上端口。"""
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            self.urls[name] = "http://127.0.0.1:" + str(server.getsockname()[1])
        return self.urls[name]

    def start_process(self, name, command, cwd, health):
        """name/command/cwd为真实入口；health为该服务健康地址，30秒内必须就绪。"""
        child = self.manager.spawn(ProcessSpec(name, command, cwd=cwd, env=self.env,
                                               log_path=self.out / (name + ".log")))
        self.names.append(name)
        deadline = time.monotonic() + 30
        client = JsonHttpClient(health, timeout=1, redirect=name == "harness")
        while time.monotonic() < deadline:
            if child.poll() is not None:
                raise RuntimeError(name + "提前退出；查对应隔离日志")
            try:
                ready = self.is_ready(name, client)
                if ready:
                    print(name + " ready", flush=True)
                    return
            except OSError:
                pass
            time.sleep(.2)
        raise TimeoutError(name + "未就绪")

    def verify_terminal_roundtrip(self, registry, client, key):
        """registry/client/key为目录、终端API与固定ID；经Facts准入后执行隔离本机probe并查询结果。"""
        facts = FactsClient(registry.get_service("facts")["baseURL"])
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                rows = facts.devices()["devices"]
                if any(row.get("id") == "stackAcceptanceFixture" and row.get("online") is True for row in rows):
                    break
            except (OSError, RuntimeError, ValueError):
                pass
            time.sleep(.2)
        else:
            raise RuntimeError("Facts未确认隔离本机设备在线")
        body = {"deviceId": "stackAcceptanceFixture", "command": {"id": key, "type": "probe"}}
        reply = client.request_json("POST", "/v1/commands", body)
        if reply.get("id") != key:
            raise RuntimeError("本机probe未获得原请求ID")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            record = client.request_json("GET", "/v1/commands/" + key)
            if record.get("state") == "done":
                if record.get("result") != {"ok": True, "protocol": "synlove-terminal-v1"}:
                    raise RuntimeError("隔离本机probe未成功")
                return body
            time.sleep(.05)
        raise TimeoutError("隔离本机probe回执超时")

    def run_acceptance(self):
        """无参数；按依赖启动真实宿主，复核存活及中继连接，最后恢复配置并回收自有进程。"""
        result = {"ok": False, "scope": "isolated_process_smoke", "artifactRoot": str(self.out), "android": "not_tested",
                  "modelInference": "not_tested", "harnessWeb": "not_started", "services": {}}
        try:
            cfg = json.loads((self.root / "config/serviceConfig.example.json").read_text("utf-8"))
            for name, item in cfg["services"].items():
                item["baseURL"] = self.allocate_url(name) + ("/v1" if name in ("core", "facts", "channels", "proactive") else "")
                item["management"] = "external"
                item["watchdog"] = {"enabled": False}
                item.pop("apiKeyEnv", None)
            self.allocate_url("hub")
            self.allocate_url("voice")
            self.allocate_url("harness")
            self.allocate_url("conversation")
            cfg["watchdog"] = {"services": []}
            cfg["services"]["core"].update(webURL=self.urls["harness"], upstreamURL=self.urls["console"])
            cfg["services"]["primaryAgent"]["baseURL"] = self.urls["conversation"]
            cfg["services"]["channels"].update(voiceBaseURL=self.urls["voice"],
                weixinAdminURL=self.allocate_url("weixin"),
                terminalAdminURL=self.urls["terminal"])
            cfg["services"]["plugins"].update(pluginData={name: {"root": str(self.out / name)}
                for name in ("reminders", "news", "video")}, timelineDir=str(self.out / "timeline"),
                graphDir=str(self.out / "graph"), notebookDir=str(self.out / "notebook"))
            path = self.out / "ServiceConfig.json"
            path.write_text(json.dumps(cfg), encoding="utf-8")
            self.env.update(SYNLOVE_SERVICE_CONFIG=str(path), SYNLOVE_MODEL_CONFIG_DIR=str(self.out),
                SYNLOVE_AGENT_ROOT=str(self.root), DSH_PROACTIVE_ENABLED="0", DSH_HOME=str(self.out / "home"),
                SYNLOVE_CORE_BASE_URL=cfg["services"]["core"]["baseURL"], SYNLOVE_CORE_WEBURL=self.urls["harness"])
            self.env.pop("DSH_WEIXIN_INJECT_PORT", None)
            self.env.pop("DSH_HARNESS_PORT", None)
            (self.out / "modelConfig.json").write_text('{"providers":{}}', encoding="utf-8")
            (self.out / "secrets.json").write_text('{}', encoding="utf-8")
            # 本验收不允许真实平台账号，避免测试宿主接管用户平台连接。
            channels = ChannelBootstrap(self.root).snapshot()
            if channels.get("qq") or channels.get("weixin"):
                raise RuntimeError("隔离源码根含平台账号，拒绝运行宿主验收")
            registry = ServiceCatalog(path, root=self.root)
            registry.apply_environment(self.env)
            self.env.update(DSH_DEFAULT_PROVIDER="fixture-proxy", DSH_DEFAULT_MODEL="fixture-model")
            core_patch = CoreRuntimeRegistration(self.root, self.out / "AbsentProfile.yml",
                                                self.out / "home").build_patch()
            self.write_config(self.root / "config/voiceConfig.json", {"enabled": False})
            self.write_config(self.root / "config/screenInitiative.json", {"enabled": False, "devices": []})
            self.write_config(self.root / "config/audioRouting.json", {"devices": [], "listenDevices": []})
            self.write_config(self.root / "config/terminalConnection.json", {"adminURL": self.urls["terminal"],
                "adminToken": "isolated-acceptance-fixture-token", "repositoryRoot": str(self.root.parent / "terminal-pc")})
            self.write_config(self.root / "config/terminal/ServerConfig.json", {
                "adminPort": int(self.urls["terminal"].rsplit(":", 1)[1]), "adminToken": "isolated-acceptance-fixture-token",
                "runtimeDir": str(self.out / "terminal"), "keyPath": str(self.out / "terminal-key.pem"),
                "relayURL": self.urls["hub"], "relayToken": "isolated-acceptance-fixture-token", "hostShellEnabled": False,
                "hostDeviceId": "stackAcceptanceFixture"})
            from terminalService.fleetService.DeviceStore import DeviceStore
            store = DeviceStore(self.out / "terminal/devices.sqlite")
            try:
                store.reserve_device({"deviceId": "stackAcceptanceFixture", "name": "隔离宿主",
                                      "kind": "windows", "transport": "direct"})
            finally:
                store.close()
            hub = self.out / "HubConfig.json"
            hub.write_text(json.dumps({"host": "127.0.0.1", "port": int(self.urls["hub"].rsplit(":", 1)[1]),
                "token": "isolated-acceptance-fixture-token", "logLevel": "error", "logFile": str(self.out / "hub-events.log")}), encoding="utf-8")
            python = sys.executable
            self.start_process("hub", ["node", str(self.root / "terminalService/relayHub/dist/tools/startHub.js"),
                "--config", str(hub)], self.root, self.urls["hub"])
            backend = self.root.parent / "backend-service"
            model_registry = self.out / "ModelRegistry.json"
            model_registry.write_text('{"version":1,"models":[],"cloud":{"enabled":true}}', encoding="utf-8")
            self.start_process("modelhub", [python, "-X", "utf8", "-m", "modelHub.runModelHub", "--root", str(backend),
                "--config", str(model_registry),
                "--port", self.urls["modelhub"].rsplit(":", 1)[1]], backend, self.urls["modelhub"])
            commands = {
                "harness": ["node", "backend/apps/cli/lib/bin.js", "--patch", str(core_patch), "--profile", "web",
                            "--port", self.urls["harness"].rsplit(":", 1)[1], "--no-open"],
                "core": [python, "-X", "utf8", "coreService/RunCoreService.py"],
                "plugins": [python, "-X", "utf8", "pluginService/service/PluginService.py", "--root", str(self.root)],
                "channels": [python, "-X", "utf8", "scripts/runGatewayService.py"],
                "terminal": [python, "-X", "utf8", "terminalService/RunTerminalService.py", "--root", str(self.root)],
                "facts": [python, "-X", "utf8", "scripts/runFactsService.py"],
                "proactive": [python, "-X", "utf8", "-m", "proactive.ProactiveService", "--root", str(self.root)],
                "console": ["node", "console/server.mjs", self.urls["console"].rsplit(":", 1)[1]]}
            for name, command in commands.items():
                self.start_process(name, command, self.root, self.urls[name])
            result["harnessWeb"] = "real_cli_root_http_200"
            ready = CoreReadiness(registry).snapshot()
            result["coreReadiness"] = ready
            if not all(ready.values()):
                try:
                    status, body = JsonHttpClient(timeout=2).request_response("GET", self.urls["harness"],
                        limit=4*1024*1024, accept_errors=True)
                    result["webReadinessDiagnostic"] = {"status": status, "bytes": len(body)}
                except Exception as error:
                    result["webReadinessDiagnostic"] = {"errorType": type(error).__name__}
                raise RuntimeError("真实Harness中的Core会话插件未就绪")
            identity = JsonHttpClient(self.urls["conversation"]).request_json("GET", "/healthz")
            if identity != {"ok": True, "service": "core-conversation", "protocol": 1}:
                raise RuntimeError("Core会话入口身份不符")
            result["coreConversation"] = "real_cli_plugin_healthz"
            terminal_client = JsonHttpClient(self.urls["terminal"], token="isolated-acceptance-fixture-token")
            first_key = uuid.uuid4().hex
            original = self.verify_terminal_roundtrip(registry, terminal_client, first_key)
            if not self.manager.stop("facts", tree=True):
                raise RuntimeError("不能停止本轮Facts依赖")
            blocked = {"deviceId": "stackAcceptanceFixture", "command": {"id": uuid.uuid4().hex, "type": "probe"}}
            status, data = terminal_client.request_response("POST", "/v1/commands", encode_json(blocked), accept_errors=True)
            if status != 503 or json.loads(data).get("code") != "facts_unavailable":
                raise RuntimeError("Facts停止后终端仍接受新指令，或错误协议不符")
            if terminal_client.request_json("POST", "/v1/commands", original).get("id") != first_key:
                raise RuntimeError("Facts停止后旧请求ID不能恢复")
            self.names.remove("facts")
            self.start_process("facts", commands["facts"], self.root, self.urls["facts"])
            self.verify_terminal_roundtrip(registry, terminal_client, uuid.uuid4().hex)
            result["terminalFactsDependency"] = {"probeExecuted": True, "factsDownNewCommand": 503,
                "factsDownPriorIdRecovered": True, "factsRestartProbeExecuted": True}
            for name in self.names:
                if not self.manager.status(name)["running"]:
                    raise RuntimeError(name + "未持续运行")
                result["services"][name] = {"running": True}
            result["samples"] = 0
            observed = time.monotonic()
            for index in range(4):
                if index:
                    time.sleep(12)
                for name in self.names:
                    if not self.manager.status(name)["running"]:
                        raise RuntimeError(name + "在观察期间退出")
                    client = JsonHttpClient(self.urls[name], timeout=3, redirect=name == "harness")
                    ready = self.is_ready(name, client)
                    if not ready:
                        raise RuntimeError(name + "在观察期间探活失败")
                result["samples"] += 1
                if not CoreReadiness(registry).check_ready():
                    raise RuntimeError("观察期间Core网页或会话入口失去就绪")
                print("heartbeat sample " + str(index + 1), flush=True)
            result["observedSeconds"] = round(time.monotonic() - observed, 2)
            value = JsonHttpClient(self.urls["terminal"], token="isolated-acceptance-fixture-token").request_json("GET", "/v1/health")
            result["terminalRelayConnected"] = value.get("relayConnected")
            result["ok"] = True
        finally:
            result["stopped"] = {name: self.manager.stop(name, tree=True) for name in reversed(self.names)}
            result["portsReleased"] = True
            for name in self.names:
                with socket.socket() as check:
                    check.settimeout(.5)
                    if check.connect_ex(("127.0.0.1", int(self.urls[name].rsplit(":", 1)[1]))) == 0:
                        result["portsReleased"] = False
            if "conversation" in self.urls:
                with socket.socket() as check:
                    if check.connect_ex(("127.0.0.1", int(self.urls["conversation"].rsplit(":", 1)[1]))) == 0:
                        result["portsReleased"] = False
            for path, original in self.files.items():
                if original is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(original)
            (self.out / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
            print(json.dumps(result), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    StackHostAcceptance(parser.parse_args().root).run_acceptance()
