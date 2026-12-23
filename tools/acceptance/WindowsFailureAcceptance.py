"""功能：验收 Windows 插件对无效窗口和上游进程退出的实际回执。
实现：独立 Plugins HTTP 和真实 Windows MCP 进程，只尝试切换随机不存在的窗口。
注册参数：root 为新隔离目录，python 为安装 Windows MCP 的解释器。
"""
import json
import os
import secrets
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

import psutil
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.transport.HttpJson import JsonHttpClient
from pluginService.service.PluginService import PluginService


class WindowsFailureAcceptance:
    """保留闭环实测的回执、上游资源和重启结果。"""

    def run(self, root, python):
        """root/python 是隔离根和 Windows MCP 解释器；只管理本轮启动的进程。"""
        root.mkdir()
        shutil.copytree("pluginService", root / "pluginService")
        (root / "config").mkdir()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        token = secrets.token_urlsafe(40)
        config = {"url": f"http://127.0.0.1:{port}/mcp", "enabled": True,
                  "token": token, "toolCallTimeoutMs": 5000}
        (root / "config/windowsMcpConfig.json").write_text(json.dumps(config), encoding="utf8")
        # 为隔离插件宿主登记唯一的数据归属，避免从退役业务服务配置回退。
        service_config = {"version": 1, "services": {"plugins": {
            "baseURL": "http://127.0.0.1:8830", "management": "managed",
            "timelineDir": "runtime/timeline", "graphDir": "runtime/graph",
            "notebookDir": "runtime/dsh/notebook", "pluginData": {
                "reminders": {"root": "runtime/pluginData/reminders"},
                "news": {"root": "runtime/pluginData/news"},
                "video": {"root": "runtime/pluginData/video"}
            }}}}
        (root / "config/serviceConfig.json").write_text(
            json.dumps(service_config, ensure_ascii=False), encoding="utf8")
        env = dict(os.environ, WINDOWS_MCP_AUTH_KEY=token, PYTHONUTF8="1",
                   ANONYMIZED_TELEMETRY="false", DO_NOT_TRACK="1")
        manager = ProcessManager(root)
        command = [str(python.resolve()), "-m", "windows_mcp", "serve",
                   "--transport", "streamable-http", "--host", "127.0.0.1", "--port", str(port)]

        def start(name):
            """name 是该次独立宿主登记名；等待实际监听成功。"""
            child = manager.spawn(ProcessSpec(name, command, cwd=root, env=env,
                                  log_path=root / (name + ".log")))
            stop = time.monotonic() + 20
            while child.poll() is None and time.monotonic() < stop:
                with socket.socket() as sock:
                    if sock.connect_ex(("127.0.0.1", port)) == 0:
                        return child
                time.sleep(.1)
            raise RuntimeError(f"上游未启动：{child.poll()}")

        service = PluginService(root, port=0)
        worker = threading.Thread(target=service.serve_forever, daemon=True)
        try:
            first = start("windows-first")
            worker.start()
            stop = time.monotonic() + 10
            while service.server is None and worker.is_alive() and time.monotonic() < stop:
                time.sleep(.02)
            client = JsonHttpClient(f"http://127.0.0.1:{service.server.server_port}", timeout=10)
            title = "SynLove Acceptance Missing " + secrets.token_hex(16)

            def call(phase, name, args, child=None):
                """phase/name/args 是验收阶段、工具名和参数；child 用于采样上游资源。"""
                req = {"jsonrpc":"2.0", "id":phase, "method":"tools/call",
                       "params":{"name":name, "arguments":args}}
                tick, cpu = time.monotonic(), time.process_time()
                proc = psutil.Process(child.pid) if child else None
                before = sum(proc.cpu_times()[:2]) if proc else None
                reply = client.request_json("POST", "/mcp", req)
                result = reply.get("result", {})
                if name == "windows_tools" and not result.get("isError") and "error" not in reply:
                    result["content"] = [{"type":"text", "toolCount":len(json.loads(result["content"][0]["text"]))}]
                print(json.dumps({"phase":phase, "target":"isolated Plugins HTTP → Windows MCP",
                    "http":200, "input":req, "receipt":reply,
                    "ms":round((time.monotonic()-tick)*1000), "clientCpuMs":round((time.process_time()-cpu)*1000),
                    "endpoint":dict(pid=child.pid, rssBytes=proc.memory_info().rss,
                        cpuMs=round((sum(proc.cpu_times()[:2])-before)*1000)) if proc else None},
                    ensure_ascii=False), flush=True)
                return result

            initial = call("initial", "windows_tools", {}, first)
            assert initial["content"][0]["toolCount"] > 0
            missing = call("missing-window", "windows_call",
                           {"tool":"App", "arguments":{"mode":"switch","name":title}}, first)
            unknown = call("unknown-tool", "windows_call", {"tool":"AcceptanceUnknownTool","arguments":{}}, first)
            assert manager.stop("windows-first", tree=True)
            print(json.dumps({"phase":"terminated", "pid":first.pid, "exitCode":first.poll()}), flush=True)
            offline = call("endpoint-unavailable", "windows_tools", {})
            second = start("windows-second")
            recovery = call("restarted", "windows_tools", {}, second)
            assert first.pid != second.pid
            missing_text = " ".join(str(item.get("text", "")) for item in missing.get("content", []))
            assert (missing.get("isError") or "No windows found" in missing_text) \
                and unknown.get("isError") and offline.get("isError")
            if recovery.get("isError"):
                assert recovery["content"][0]["text"] == "MCP HTTP 404"
                recovery = call("restarted-second-attempt", "windows_tools", {}, second)
            assert recovery["content"][0]["toolCount"] == initial["content"][0]["toolCount"]
            print(json.dumps({"phase":"assessment", "passed":True}), flush=True)
        finally:
            for name in ("windows-first","windows-second"):
                if manager.status(name)["running"]:
                    manager.stop(name, tree=True)
            if service.server:
                service.server.shutdown()
                worker.join(5)


if __name__ == "__main__":
    WindowsFailureAcceptance().run(Path(sys.argv[1]), Path(sys.argv[2]))
