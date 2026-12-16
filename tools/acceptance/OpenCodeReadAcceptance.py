"""功能：验收 OpenCode 经插件 MCP 读取隔离工作区中的随机挑战值。
实现：启用一个现有模型来源，权限只准读目标源码，隔离运行时数据和全部模型会话。
注册参数：binary 为原生 CLI，provider_config 为私有配置路径，model 为已配置模型。
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sys
import tempfile
import time

import psutil
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.transport.HttpJson import JsonHttpClient


class OpenCodeReadAcceptance:
    """通过真实只读工具和模型输出验证源码报告。"""

    def run(self, binary, provider_config, model):
        """binary/provider_config/model 定位真实 CLI 及已有 provider，值不进入日志。"""
        with tempfile.TemporaryDirectory(prefix="SynLoveOpenCodeRead-") as folder:
            root = Path(folder)
            work = root / "Workspace"
            work.mkdir()
            config = root / "config"
            config.mkdir()
            shutil.copytree("pluginService/plugins/coding", root / "pluginService/plugins/coding",
                            ignore=shutil.ignore_patterns("__pycache__"))
            challenge = secrets.token_hex(16)
            source = work / "queue.py"
            source.write_text(f"def drain(items):\n    return [] if None in items else items\n\nPROBE = {challenge!r}\n",
                              encoding="utf-8")
            before = source.read_bytes()
            ports = {}
            for name in ("opencode", "plugins"):
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", 0))
                    ports[name] = listener.getsockname()[1]
            origins = {name: f"http://127.0.0.1:{port}" for name, port in ports.items()}
            (config / "serviceConfig.json").write_text(json.dumps({"version": 1, "services": {
                name: {"baseURL": url, "management": "external"} for name, url in origins.items()
            }}), encoding="utf-8")
            (config / "executionConfig.json").write_text(json.dumps({"allowRun": True,
                "workspaces": {"fixture": str(work)}, "binaries": {"opencode": str(binary)}}), encoding="utf-8")
            provider = model.split("/", 1)[0]
            private = json.loads(provider_config.read_text("utf-8-sig"))["provider"][provider]
            private_path = root / "OpenCodePrivate.json"
            private_path.write_text(json.dumps({"model": model, "provider": {provider: private},
                "permission": {"*": "deny", "read": {"*": "deny", "queue.py": "allow",
                    source.as_posix(): "allow", str(source): "allow"}}}), encoding="utf-8")
            env = {k:v for k,v in os.environ.items() if not k.startswith(("OPENCODE_", "SYNLOVE_", "DSH_"))}
            env.update(PYTHONPATH=str(Path.cwd()), OPENCODE_CONFIG=str(private_path),
                       OPENCODE_DATA_DIR=str(root / "OpenCodeData"), XDG_DATA_HOME=str(root / "LocalData"),
                       XDG_CONFIG_HOME=str(root / "LocalConfig"), XDG_CACHE_HOME=str(root / "LocalCache"),
                       XDG_STATE_HOME=str(root / "LocalState"), OPENCODE_DISABLE_AUTOUPDATE="true")
            password = secrets.token_hex(24)
            env.update(OPENCODE_PASSWORD=password, OPENCODE_SERVER_PASSWORD=password)
            manager = ProcessManager(root)
            opencode = manager.spawn(ProcessSpec("opencode", [str(binary), "serve",
                "--hostname", "127.0.0.1", "--port", str(ports["opencode"])], cwd=work, env=env,
                log_path=root / "OpenCodeHost.log"))
            try:
                self.wait(origins["opencode"], "/", opencode)
                plugin = manager.spawn(ProcessSpec("plugins", [sys.executable, "-X", "utf8", "-m",
                    "pluginService.service.PluginService", "--root", str(root), "--port", str(ports["plugins"])],
                    cwd=root, env=env, log_path=root / "PluginHost.log"))
                try:
                    self.wait(origins["plugins"], "/health", plugin)
                    args = {"action": "run", "workspace": "fixture", "model": model, "timeoutSec": 100,
                        "prompt": "Use the read tool on queue.py only. Report the exact PROBE constant and what "
                                  "drain([1, None]) returns and why. Never edit a file or run a shell command."}
                    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                        "name": "server_opencode", "arguments": args}}
                    start = time.monotonic()
                    proc = psutil.Process(opencode.pid)
                    cpu = proc.cpu_times()
                    http, raw = JsonHttpClient(origins["plugins"]).request_response("POST", "/mcp",
                        json.dumps(body).encode(), timeout=115, accept_errors=True)
                    receipt = json.loads(raw)
                    after = proc.cpu_times()
                    text = receipt.get("result", {}).get("structuredContent", {}).get("text", "")
                    if isinstance(private.get("options", {}).get("apiKey"), str):
                        key = private["options"]["apiKey"]
                        if (key and key in raw.decode()) or password in raw.decode():
                            raise RuntimeError("私有凭据出现在工具回执")
                    matched = challenge in text and "[]" in text
                    print(json.dumps({"target": "插件 MCP → 隔离 OpenCode 原生服务 → 已配置模型",
                        "input": body, "http": http, "receipt": receipt, "matched": matched,
                        "sourceSha256": hashlib.sha256(before).hexdigest(), "sourceUnchanged": source.read_bytes()==before,
                        "ms": round((time.monotonic()-start)*1000),
                        "serviceCpuMs":round((after.user+after.system-cpu.user-cpu.system)*1000),
                        "serviceRssBytes":proc.memory_info().rss}, ensure_ascii=False), flush=True)
                    assert http == 200 and not receipt["result"]["isError"] and matched and source.read_bytes()==before
                    self.interactive(origins["plugins"], args, source, proc, password, private)
                finally:
                    manager.stop("plugins", tree=True)
            finally:
                manager.stop("opencode", tree=True)

    def interactive(self, origin, args, source, proc, password, private):
        """origin/args 指定 MCP 和任务，source/proc 用于检查文件与资源。"""
        challenge = secrets.token_hex(16)
        source.write_text(f"PROBE = {challenge!r}\n\ndef drain(items):\n    return [] if None in items else items\n",
                          encoding="utf-8")
        before = source.read_bytes()
        client = JsonHttpClient(origin, timeout=10)
        start, cpu = time.monotonic(), proc.cpu_times()
        ident = None
        for phase, action in (("submit", "interactive_start"), ("done", "interactive_status"),
                              ("submitCancel", "interactive_start"), ("cancel", "interactive_cancel"),
                              ("cancelled", "interactive_status")):
            request = ({"action": action, "jobId": ident} if action != "interactive_start" else {
                **args, "action": action, "prompt": "Read queue.py using the read tool. Output exactly two lines: "
                "PROBE=<exact value> and DRAIN=<return for [1,None]>. No edits or shell commands."})
            deadline = time.monotonic() + 105
            while True:
                body = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                        "params": {"name": "server_opencode", "arguments": request}}
                http, raw = client.request_response("POST", "/mcp", json.dumps(body).encode(), accept_errors=True)
                for secret in (password, private.get("options", {}).get("apiKey")):
                    if isinstance(secret, str) and secret and secret in raw.decode():
                        raise RuntimeError("私有凭据出现在工具回执")
                result = json.loads(raw)["result"]
                value = result.get("structuredContent") or result
                row = {"phase": phase, "input": request, "http": http, "receipt": value,
                       "ms": round((time.monotonic()-start)*1000)}
                print(json.dumps(row, ensure_ascii=False), flush=True)
                assert http == 200 and not result["isError"]
                if action != "interactive_status" or value["state"] not in ("starting", "running"):
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError("交互源码任务未到达终态")
                time.sleep(2)
            if action == "interactive_start":
                assert value["state"] == "running"
                ident = value["jobId"]
            elif phase == "done":
                assert value["state"] == "done" and value["exitCode"] == 0
                assert challenge in value["text"] and "DRAIN=[]" in value["text"]
            else:
                assert value["state"] == "cancelled"
        after = proc.cpu_times()
        print(json.dumps({"case": "interactive", "sourceSha256": hashlib.sha256(before).hexdigest(),
                          "sourceUnchanged": source.read_bytes() == before,
                          "serviceCpuMs": round((after.user+after.system-cpu.user-cpu.system)*1000),
                          "serviceRssBytes": proc.memory_info().rss}, ensure_ascii=False), flush=True)
        assert source.read_bytes() == before

    @staticmethod
    def wait(origin, path, child):
        """origin/path 指定健康检查，child 为本轮独立进程句柄。"""
        deadline = time.monotonic() + 12
        client = JsonHttpClient(origin, timeout=1)
        while child.poll() is None and time.monotonic() < deadline:
            try:
                client.request_bytes("GET", path)
                return
            except OSError:
                time.sleep(.15)
        raise RuntimeError(f"验收进程健康检查失败，路由为 {path}，退出码 {child.poll()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--provider-config", type=Path, required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    OpenCodeReadAcceptance().run(args.binary, args.provider_config, args.model)
