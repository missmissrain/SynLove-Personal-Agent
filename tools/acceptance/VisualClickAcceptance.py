"""功能：联验正式 Terminal 截图、像素识别、插件 Windows MCP 点击和回读。
参数：隔离运行目录、安装 Windows MCP 的 Python，可选 Core 验收入口。只点击本轮测试窗口。
"""
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sys
import threading
import time

import psutil
from PIL import Image, ImageChops
from facts.FactsService import FactsService
from facts.DeviceFactStore import DeviceFactStore
from terminalService.fleetService.DeviceStore import DeviceStore
from http.server import BaseHTTPRequestHandler
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.terminal.TerminalApiClient import TerminalApiClient
from kernel.transport.HttpJson import JsonHttpClient
from pluginService.service.PluginService import PluginService
from terminalService.TerminalRuntime import TerminalRuntime
from terminalService.tools.ScreenCaptureTransfer import ScreenCaptureTransfer


class VisualClickAcceptance:
    """真实 Windows 桌面回路；全屏临时文件留在隔离目录并立即清理。"""

    def run(self, root, python, core_entry=None):
        """root 是隔离目录，python 是 Windows MCP 解释器，core_entry 指定真实 Core 会话驱动。"""
        root.mkdir()
        settings = root / "config"
        (settings / "terminal").mkdir(parents=True)
        shutil.copytree("pluginService", root / "pluginService")
        if core_entry:
            for directory in ("kernel","facts","terminalService","prompts"):
                shutil.copytree(directory,root/directory,
                                ignore=shutil.ignore_patterns("node_modules","__pycache__","runtime",".venv"))
        os.environ["SYNLOVE_SERVICE_CONFIG"] = str(settings / "serviceConfig.json")
        ctypes.windll.user32.SetProcessDPIAware()
        user32 = ctypes.windll.user32
        active_id = "visualAcceptanceHost"
        key = secrets.token_hex(32)
        ports = {}
        for name in ("terminal", "facts", "windows"):
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                ports[name] = sock.getsockname()[1]
        urls = {name:f"http://127.0.0.1:{port}" for name,port in ports.items()}
        services = {name:{"management":"external","baseURL":urls[name]+("/v1" if name=="facts" else "")}
                    for name in ("terminal","facts")}
        configs = {"serviceConfig.json":{"version":1,"services":services},
            "terminalConnection.json":{"adminURL":urls["terminal"],"adminToken":key,"repositoryRoot":"."},
            "terminal/ServerConfig.json":{"adminPort":ports["terminal"],"adminToken":key,
                "relayURL":"http://127.0.0.1:1","relayToken":key,"hostDeviceId":active_id,"hostShellEnabled":True,
                "runtimeDir":"runtime/terminal","keyPath":"runtime/identity.pem"},
            "windowsMcpConfig.json":{"url":urls["windows"]+"/mcp","enabled":True,"token":key,"toolCallTimeoutMs":10000}}
        for name, config in configs.items():
            (settings/name).write_text(json.dumps(config),encoding="utf8")

        db = root/"runtime/terminal/devices.sqlite"
        db.parent.mkdir(parents=True)
        store = DeviceStore(db)
        try:
            store.reserve_device({"deviceId":active_id,"name":"Visual Acceptance","kind":"windows","transport":"direct"})
        finally:
            store.close()
        manager = ProcessManager(root)
        api = TerminalApiClient(settings/"terminalConnection.json")
        facts = FactsService(root, port=ports["facts"], device_store=DeviceFactStore(root/"runtime/facts/devices.sqlite"),
                             devices=lambda:api.request_json("GET","/v1/device-observations"))
        plugins = PluginService(root, port=0)
        terminal = TerminalRuntime(root)
        workers = [threading.Thread(target=host.serve_forever,daemon=True) for host in (facts, plugins)]
        title = "SynLove Visual Acceptance " + secrets.token_hex(8)
        receipt_path = root/"FixtureClick.txt"
        remote_shots = root/"runtime/terminal/fileTransfers/screenshots"
        returned_shots = root/"runtime/terminalScreenshots"
        try:
            terminal.start_runtime()
            for worker in workers:
                worker.start()
            env = dict(os.environ, WINDOWS_MCP_AUTH_KEY=key, PYTHONUTF8="1",
                       ANONYMIZED_TELEMETRY="false", DO_NOT_TRACK="1")
            windows = manager.spawn(ProcessSpec("windows",[str(python),"-m","windows_mcp","serve","--transport",
                "streamable-http","--host","127.0.0.1","--port",str(ports["windows"])],cwd=root,env=env))
            deadline = time.monotonic()+20
            while windows.poll() is None and time.monotonic() < deadline:
                with socket.socket() as sock:
                    if sock.connect_ex(("127.0.0.1",ports["windows"]))==0 and facts.server and plugins.server:
                        break
                time.sleep(.08)
            else:
                raise RuntimeError("Windows 或 HTTP 验收宿主未就绪")
            facts.refresh_devices()
            if core_entry:
                services["plugins"]={"management":"external","baseURL":f"http://127.0.0.1:{plugins.server.server_port}"}
                (settings/"serviceConfig.json").write_text(json.dumps(configs["serviceConfig.json"]),encoding="utf8")
            fact_client = JsonHttpClient(urls["facts"])
            plugin_client = JsonHttpClient(f"http://127.0.0.1:{plugins.server.server_port}",timeout=20)
            fixture = manager.spawn(ProcessSpec("fixture",[sys.executable,"-X","utf8",
                str(Path(__file__).with_name("VisualClickFixture.py").resolve()),title,str(receipt_path)],cwd=root))
            deadline = time.monotonic()+6
            while time.monotonic() < deadline:
                hwnd = user32.FindWindowW(None,title)
                if hwnd and user32.GetForegroundWindow()==hwnd:
                    break
                time.sleep(.05)
            else:
                raise RuntimeError("测试窗口没有取得前台，不执行界面输入")
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
            assert pid.value == fixture.pid
            monitor = [user32.GetSystemMetrics(index) for index in (76,77,78,79)]
            bounds = wintypes.RECT()
            assert user32.GetWindowRect(hwnd,ctypes.byref(bounds))
            capture = ScreenCaptureTransfer(api,root,server_root=root,device_facts=lambda:
                                           fact_client.request_json("GET","/v1/facts/devices")["value"])
            proc = psutil.Process()

            def shot(label, rgb):
                """label 为截图阶段，rgb 为测试区颜色；检查识别和终端传回摘要。"""
                assert user32.GetForegroundWindow()==hwnd
                facts.refresh_devices()
                begin,cpu=time.monotonic(),time.process_time()
                result = capture.capture_screen(active_id)
                meta={key:value for key,value in result.items() if key not in ("sourcePath","targetPath")}
                print(json.dumps({"phase":label,"input":{"target":active_id},"receipt":meta,
                    "localScreenGeometry":monitor,"ms":round((time.monotonic()-begin)*1000),
                    "cpuMs":round((time.process_time()-cpu)*1000),"rssBytes":proc.memory_info().rss},
                    ensure_ascii=False),flush=True)
                assert result.get("ok") and result.get("transport") == "local",result
                return recognize(label, rgb, result)

            def recognize(label, rgb, result):
                """label/rgb 指定预期颜色，result 为实际截图回执。仅打开本轮已验证的 PNG。"""
                path=Path(result["targetPath"]).resolve()
                assert path.parent == returned_shots and path.suffix == ".png"
                assert hashlib.sha256(path.read_bytes()).hexdigest() == result["sha256"]
                with Image.open(path) as page:
                    geometry = result["geometry"]
                    offset_x,offset_y,width,height = [geometry[key] for key in ("x","y","width","height")]
                    assert [offset_x,offset_y,width,height] == monitor
                    assert page.size == (geometry["imageWidth"],geometry["imageHeight"])
                    sx,sy=page.width/width,page.height/height
                    crop_box=[round((bounds.left-offset_x)*sx),round((bounds.top-offset_y)*sy),
                              round((bounds.right-offset_x)*sx),round((bounds.bottom-offset_y)*sy)]
                    crop=page.crop(crop_box).convert("RGB")
                    rgb_masks = [channel.point([255 if abs(level-value)<20 else 0 for level in range(256)])
                                 for channel,value in zip(crop.split(),rgb)]
                    mask = ImageChops.multiply(ImageChops.multiply(rgb_masks[0],rgb_masks[1]),rgb_masks[2])
                    box = mask.getbbox()
                    print(json.dumps({"phase":label+"-recognition-diagnostics","pngSize":page.size,
                        "cropBox":crop_box,"matchingPixels":mask.histogram()[255],"candidate":box},
                        ensure_ascii=False),flush=True)
                    assert box and mask.histogram()[255] >= 200
                    center=((box[0]+box[2])/2+crop_box[0],(box[1]+box[3])/2+crop_box[1])
                    point=[round(center[0]/sx+offset_x),round(center[1]/sy+offset_y)]
                    crop.crop(box).save(root/(label+".png"))
                path.unlink()
                print(json.dumps({"phase":label+"-recognized","imageBox":box,"point":point,
                    "width":round(width*sx),"height":round(height*sy)},ensure_ascii=False),flush=True)
                return point

            def require_fixture(point):
                """point 是识别坐标；实际窗口句柄与前台都必须匹配。"""
                hit = user32.WindowFromPoint(wintypes.POINT(*point))
                assert user32.GetAncestor(hit,2)==hwnd and user32.GetForegroundWindow()==hwnd

            if core_entry:
                self.drive_core(root,core_entry,env,manager,recognize,require_fixture,receipt_path)
                return

            point = shot("before",(251,25,219))
            require_fixture(point)
            args={"tool":"Click","arguments":{"loc":point,"button":"left","clicks":1}}
            msg={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"windows_call","arguments":args}}
            begin=time.monotonic()
            reply=plugin_client.request_json("POST","/mcp",msg)
            print(json.dumps({"phase":"click","target":"isolated Windows MCP window","input":msg,"receipt":reply,
                              "ms":round((time.monotonic()-begin)*1000)},ensure_ascii=False),flush=True)
            assert not reply["result"].get("isError")
            assert receipt_path.read_text("utf8")=="1"
            after = shot("after",(25,232,98))
            assert max(abs(a-b) for a,b in zip(point,after)) <= 2
            assert receipt_path.read_text("utf8")=="1"
            print(json.dumps({"phase":"verified","clickCount":1,"target":active_id},ensure_ascii=False),flush=True)
        finally:
            for name in ("fixture","windows"):
                if manager.status(name)["running"]:
                    manager.stop(name,tree=True)
            for host,worker in zip((facts,plugins),workers):
                if host.server:
                    host.server.shutdown()
                    worker.join(5)
            terminal.close_runtime()
            for directory in (remote_shots,returned_shots):
                for path in directory.glob("*.png"):
                    path.unlink()


    def drive_core(self, root, entry, env, manager, recognize, require_fixture, receipt_path):
        """root/entry/env/manager 为独立子进程配置；其余参数验证截图、前台与点击计数。"""
        phases = []

        class RecognitionHandler(BaseHTTPRequestHandler):
            """只允许本轮 Core 依次校验操作前后帧。"""

            def do_POST(self):
                """无参数；解析 Core 的截图回执，交还像素位置及本轮夹具计数。"""
                started = time.monotonic()
                try:
                    size = int(self.headers["Content-Length"])
                    assert self.path == "/verify" and 0 < size <= 8192
                    body = json.loads(self.rfile.read(size))
                    expected = "before" if not phases else "after"
                    assert len(phases) < 2 and body.get("phase") == expected
                    count = int(receipt_path.read_text("utf8")) if receipt_path.is_file() else 0
                    assert count == len(phases)
                    colors = {"before":(251,25,219),"after":(25,232,98)}
                    point = recognize(expected,colors[expected],body["capture"])
                    require_fixture(point)
                    phases.append(expected)
                    value = {"point":point,"clickCount":count,"sha256":body["capture"]["sha256"],
                             "ms":round((time.monotonic()-started)*1000)}
                    status = 200
                except Exception as error:
                    status = 409
                    value = {"error":type(error).__name__}
                raw = json.dumps(value).encode("utf8")
                self.send_response(status)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        with BoundedHttpServer(("127.0.0.1",0),RecognitionHandler) as verifier:
            worker = threading.Thread(target=verifier.serve_forever,daemon=True)
            worker.start()
            log = root/"VisualCore.log"
            args = ["node",str(entry),str(root),f"http://127.0.0.1:{verifier.server_port}/verify"]
            config = dict(env,DSH_HOME=str(root/"runtime/core-home"),SYNLOVE_WORKER_PYTHON=sys.executable,
                          SYNLOVE_SERVICE_CONFIG=str(root/"config/serviceConfig.json"))
            child = manager.spawn(ProcessSpec("core",args,cwd=Path.cwd(),env=config,log_path=log))
            try:
                code = manager.wait("core",timeout=55)
                print(log.read_text("utf8",errors="replace"),end="",flush=True)
                assert code == 0 and phases == ["before","after"] and receipt_path.read_text("utf8") == "1"
            finally:
                if child.poll() is None:
                    manager.stop("core",tree=True)
                verifier.shutdown()
                worker.join(5)


if __name__=="__main__":
    VisualClickAcceptance().run(*(Path(value).resolve() for value in sys.argv[1:]))
