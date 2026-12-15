"""功能：联验正式 Terminal 截图、像素识别、插件 Windows MCP 点击和回读。
参数：隔离运行目录、安装 Windows MCP 的 Python。只向本轮生成的测试窗口点击一次。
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
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.terminal.TerminalApiClient import TerminalApiClient
from kernel.transport.HttpJson import JsonHttpClient
from pluginService.service.PluginService import PluginService
from terminalService.TerminalRuntime import TerminalRuntime
from terminalService.tools.ScreenCaptureTransfer import ScreenCaptureTransfer


class VisualClickAcceptance:
    """真实 Windows 桌面回路；全屏临时文件留在隔离目录并立即清理。"""

    def run(self, root, python):
        """root 是新隔离目录，python 是 Windows MCP 环境解释器。"""
        root.mkdir()
        settings = root / "config"
        (settings / "terminal").mkdir(parents=True)
        shutil.copytree("pluginService", root / "pluginService")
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
            "terminalConnection.json":{"adminURL":urls["terminal"],"adminToken":key},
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
                path=Path(result["targetPath"])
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

            point = shot("before",(251,25,219))
            hit = user32.WindowFromPoint(wintypes.POINT(*point))
            assert user32.GetAncestor(hit,2)==hwnd and user32.GetForegroundWindow()==hwnd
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


if __name__=="__main__":
    VisualClickAcceptance().run(*(Path(value).resolve() for value in sys.argv[1:]))
