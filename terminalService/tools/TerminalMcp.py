"""终端MCP：查询登记设备、远控、音乐与SSH文件搬运；复用私有目标配置，不回传凭据。

参数config为服务器管理员JSON；保留remote_cmd工具别名以兼容主程序现有工具描述。
"""
import argparse
import base64
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from terminalService.TerminalRepo import TerminalRepo
from terminalService.TerminalServerConfig import TerminalServerConfig
from kernel.terminal.TerminalApiClient import TerminalApiClient
from terminalService.fileTransfer.DeviceFileService import DeviceFileService
from terminalService.fileTransfer.FileTransferTools import FileTransferTools
from terminalService.tools.ScreenCaptureTransfer import ScreenCaptureTransfer
from terminalService.tools.AudioRouteTools import AudioRouteTools


class TerminalMcp:
    """向欣爱提供设备列表与按能力执行的统一工具。"""

    def __init__(self,config):
        """config 为管理员配置路径或字典，文件路径同时用于定位主仓共享客户端。"""
        home = Path(__file__).resolve().parents[2]
        candidate = Path(config).resolve().parent.parent if not isinstance(config, dict) else home
        self.project = candidate if (candidate / "config/terminalConnection.json").is_file() else home
        bridge = self.project / "config/terminalConnection.json"
        repo = TerminalRepo(self.project)
        if bridge.is_file():
            component = repo.ensure_importable()
        elif isinstance(config, dict) and isinstance(config.get("repositoryRoot"), str):
            raw = Path(config["repositoryRoot"])
            component = (raw if raw.is_absolute() else self.project / raw).resolve()
            if not (component / "terminalConnection/protocol/DeviceProfile.py").is_file():
                raise FileNotFoundError("终端 MCP 设备协议仓库不可用：" + str(component))
            if str(component) not in sys.path:
                sys.path.insert(0, str(component))
        else:
            raise FileNotFoundError("终端 MCP 缺少桥接配置：" + str(bridge))
        self.component = component
        from terminalService.fileTransfer.RemoteTargetConfig import RemoteTargetConfig
        self.client=TerminalApiClient(config)
        # 桥接配置负责定位私有维护仓库；工具只接受预先登记的目标别名。
        root = self.client.config.get("maintenanceRoot") or self.client.config.get("repositoryRoot")
        if root:
            base = Path(config).resolve().parent.parent if not isinstance(config, dict) else self.project
            root = (base / root).resolve()
        else:
            root = component
        self.files=FileTransferTools(DeviceFileService(RemoteTargetConfig(root),self.client,
                                                       device_facts=self.device_facts))
        # adb 桥配置：Android 终端在锁屏、输入法受阻时改用 shell 身份执行，密钥只留在服务器配置里。
        self.bridge=self.client.config.get("androidBridge") or {}
        # 自动迭代配置：定位个人实例仓库、解释器与脚本，供 system_iteration 调用。
        self.iteration=self.client.config.get("iteration") or {}
        self.iteration_root=Path(self.iteration.get("root") or root or Path.cwd()).resolve()
        # 静默预演配置：场景清单与调度脚本，供 system_rehearsal 调用。
        self.rehearsal=self.client.config.get("rehearsal") or {}
        # 服务端脚本和媒体转换统一经个人代理的进程层启动，避免工具层直接创建子进程。
        if str(self.project) not in sys.path:
            sys.path.insert(0, str(self.project))
        from kernel.process.ProcessManager import ProcessManager
        self.processes = ProcessManager(self.project)

    def device_facts(self):
        """无参数。延迟加载主仓共享客户端，查询 Facts 的在线状态。"""
        project = str(self.project)
        if project not in sys.path:
            sys.path.insert(0, project)
        from facts.FactsClient import facts_client
        return facts_client(root=self.project).devices()

    def lookup_device_info(self, device):
        """device为终端ID；从终端服务读取签名公钥，不访问终端清单数据库。"""
        value = self.client.request_json("GET", "/v1/device-identity/" + device)
        return value.get("device") or {}

    def list_tools(self):
        """无参数；给出兼容旧工具名与显式终端工具名的稳定协议。"""
        target={"type":"string","description":"设备列表返回的设备ID，不要猜测"}
        return [
            {"name":name,"description":"列出已登记设备、在线状态、名称、类型与可用能力。",
             "inputSchema":{"type":"object","properties":{}}} for name in ("terminal_devices","remote_cmd_list")
        ]+[
            {"name":"terminal_software_find","description":"只读查找指定设备的软件。查询配置、PATH、注册表、运行进程和版本安装目录；返回候选绝对路径，未找到不代表未安装。先查设备列表，不要在另一台设备代查。",
             "inputSchema":{"type":"object","properties":{"target":target,"name":{"type":"string","minLength":1,"maxLength":80}},
                            "required":["target","name"],"additionalProperties":False}},
            {"name":"remote_screen_capture","description":"截取指定在线终端当前交互桌面的屏幕并回传PNG文件；先确认设备具有screen.capture能力。",
             "inputSchema":{"type":"object","properties":{"target":target},"required":["target"],"additionalProperties":False}},
            {"name":"remote_cmd_probe","description":"检查指定终端的实际签名通信与执行器。",
             "inputSchema":{"type":"object","properties":{"target":target},"required":["target"]}},
            {"name":"remote_gui","description":"在已授权的Windows终端读取前台窗口或执行结构化鼠标键盘动作；预演时先使用status、截图和导航动作，禁止点击签到提交按钮。",
             "inputSchema":{"type":"object","properties":{"target":target,"action":{"type":"string"},
                 "x":{"type":"integer"},"y":{"type":"integer"},"delta":{"type":"integer"},
                 "key":{"type":"string"},"keys":{"type":"array","items":{"type":"string"}},
                 "text":{"type":"string"}},"required":["target","action"]}},
            {"name":"android_ui_tree","description":"读取已开启无障碍服务的 Android 终端当前前台控件树；返回控件文本、描述、viewId、边界和交互属性。",
             "inputSchema":{"type":"object","properties":{"target":target,
                 "maxDepth":{"type":"integer","minimum":1,"maximum":12},
                 "maxNodes":{"type":"integer","minimum":1,"maximum":2000}},"required":["target"]}},
            {"name":"android_gui_action","description":"在已开启无障碍服务的 Android 终端执行点击、长按、滚动、输入、返回、主页或最近任务动作。",
             "inputSchema":{"type":"object","properties":{"target":target,"action":{"type":"string",
                 "enum":["click","longClick","scrollForward","scrollBackward","input","back","home","recents"]},
                 "viewId":{"type":"string"},"text":{"type":"string"},"contentDescription":{"type":"string"},
                 "index":{"type":"integer"}},"required":["target","action"]}},
            {"name":"android_screen_capture","description":"通过 Android 无障碍截图接口获取当前屏幕的轻量 JPEG Base64；需要用户先在系统设置中开启 SynLove 无障碍服务。",
             "inputSchema":{"type":"object","properties":{"target":target,
                 "maxWidth":{"type":"integer","minimum":160,"maximum":640},
                 "jpegQuality":{"type":"integer","minimum":25,"maximum":70}},"required":["target"]}},
            {"name":"android_tap","description":"在 Android 终端按屏幕坐标点按，用于控件树无点击节点的自绘界面。",
             "inputSchema":{"type":"object","properties":{"target":target,
                 "x":{"type":"integer","minimum":0},"y":{"type":"integer","minimum":0},
                 "durationMs":{"type":"integer","minimum":40,"maximum":3000}},"required":["target","x","y"],
                 "additionalProperties":False}},
            {"name":"android_swipe","description":"在 Android 终端按屏幕坐标滑动，用于翻页、列表滚动与手势解锁。",
             "inputSchema":{"type":"object","properties":{"target":target,
                 "x":{"type":"integer","minimum":0},"y":{"type":"integer","minimum":0},
                 "x2":{"type":"integer","minimum":0},"y2":{"type":"integer","minimum":0},
                 "durationMs":{"type":"integer","minimum":60,"maximum":3000}},
                 "required":["target","x","y","x2","y2"],"additionalProperties":False}},
            {"name":"android_media_push","description":"把图片、音频或视频推送到 Android 终端桌面播放器；终端下载到缓存后在右侧媒体窗播放，支持视频与音频。",
             "inputSchema":{"type":"object","properties":{"target":target,
                 "url":{"type":"string","minLength":8,"maxLength":512},
                 "kind":{"type":"string","enum":["image","video","audio"]}},
                 "required":["target","url"],"additionalProperties":False}},
            {"name":"android_notices","description":"读取 Android 终端的通知列表（应用名、标题、正文、长文本、时间）。默认最近 60 分钟、最多 12 条；可按需清空；action=selftest 会写入一条自检通知用于验证读取链路。",
             "inputSchema":{"type":"object","properties":{"target":target,
                 "action":{"type":"string","enum":["list","clear","selftest"]},
                 "sinceMinutes":{"type":"integer","minimum":1,"maximum":1440},
                 "limit":{"type":"integer","minimum":1,"maximum":20}},"required":["target"],
                 "additionalProperties":False}},
            {"name":"android_media_control","description":"控制 Android 终端的多媒体播放器：播放、暂停、切换、停止、查询状态，以及小屏/全屏切换（expand 全屏、collapse 小屏）。",
             "inputSchema":{"type":"object","properties":{"target":target,
                 "action":{"type":"string","enum":["play","pause","toggle","stop","status",
                     "expand","collapse"]}},
                 "required":["target","action"],"additionalProperties":False}},
            {"name":"android_update_status","description":"查看 Android 终端的 OTA 下载与安装进度。",
             "inputSchema":{"type":"object","properties":{"target":target},"required":["target"],
                 "additionalProperties":False}},
            {"name":"android_install_apk","description":"让 Android 终端从服务器直链下载 APK、校验 SHA-256 并提交安装会话；需要终端已允许安装未知来源应用，用户需在系统弹窗确认。",
             "inputSchema":{"type":"object","properties":{"target":target,
                 "url":{"type":"string","minLength":8,"maxLength":512},
                 "sha256":{"type":"string","maxLength":64}},"required":["target","url"],
                 "additionalProperties":False}},
            {"name":"system_rehearsal","description":"静默预演：自己摸清某个流程而不真的完成它。action=list 看有哪些场景与上次预演时间；due 列出到点的场景；run 发起一次预演（可带 scenario 名称，如「点外卖」）。预演全程静默，不会给主人发消息；遇到支付/提交订单/打卡等不可逆动作一律停手。",
             "inputSchema":{"type":"object","properties":{
                 "action":{"type":"string","enum":["list","due","run"]},
                 "scenario":{"type":"string","maxLength":32}},"required":["action"],
                 "additionalProperties":False}},
            {"name":"system_iteration","description":"自动迭代轮次管理。action=list 查看待确认轮次改了什么；apply 在主人明确同意后应用补丁到生产、提交 main、推送 GitHub 并重启；discard 丢弃本轮分支。未收到主人同意时不要调用 apply。",
             "inputSchema":{"type":"object","properties":{
                 "action":{"type":"string","enum":["list","apply","discard"]},
                 "round":{"type":"string","maxLength":32},
                 "restart":{"type":"boolean"}},"required":["action"],
                 "additionalProperties":False}},
            {"name":"android_shell","description":"以 adb 的 shell 身份在已授权的 Android 终端执行系统命令（不要带 adb 前缀，一次只传一条命令，不支持管道和重定向）。可完成输入文字、按键、坐标点击、写安全设置、读属性等无障碍做不到的操作；微信输入优先用它。",
             "inputSchema":{"type":"object","properties":{"target":target,"command":{"type":"string","minLength":1},
                 "timeoutSec":{"type":"integer","minimum":1,"maximum":100}},"required":["target","command"],
                 "additionalProperties":False}},
            {"name":"android_unlock","description":"解锁 Android 终端：先查锁屏状态，若在锁屏则唤醒屏幕、输入已配置的 PIN 并回车，再回读锁屏状态。已解锁时不会输入任何字符。",
             "inputSchema":{"type":"object","properties":{"target":target},"required":["target"],
                 "additionalProperties":False}},
            {"name":"remote_cmd_run","description":"在明确选中的在线设备执行已授权命令；先查看设备能力，超时不重放。",
             "inputSchema":{"type":"object","properties":{"target":target,"command":{"type":"string"},
                 "timeoutSec":{"type":"integer","minimum":1,"maximum":120}},"required":["target","command"]}},
            {"name":"terminal_media_play","description":"把服务器上的音频文件通过 file.stream 直传到指定在线终端的 SynLoveMedia 并用媒体播放器播放。先确认设备在线且具备 file.stream 与 music.play；只接受服务器本地音频文件，单次最大8MiB；返回终端真实播放状态。",
             "inputSchema":{"type":"object","properties":{"target":target,
                 "path":{"type":"string","description":"服务器本地音频绝对路径"},
                 "volume":{"type":"integer","minimum":0,"maximum":100},
                 "kind":{"type":"string","enum":["audio","video","image"],"description":"媒体类型，默认audio；图片默认展示5秒"},
                 "duration":{"type":"integer","minimum":1,"maximum":3600,"description":"图片展示秒数，默认5"},
                 "song":{"type":"object"}},"required":["target","path"],"additionalProperties":False}},
            {"name":"terminal_music","description":"控制指定设备的音乐：查询、暂停、继续、停止。点歌仍使用酷狗工具。",
             "inputSchema":{"type":"object","properties":{"target":target,
                 "action":{"type":"string","enum":["status","pause","resume","stop"]}},"required":["target","action"]}}
        ]+self.files.list_tools()+AudioRouteTools(self.client).list_tools()

    def handle_message(self,message):
        """message为JSON-RPC；调用失败返回isError，不伪造设备执行成功。"""
        if not isinstance(message, dict):
            return {"jsonrpc":"2.0","id":None,"error":{"code":-32600,"message":"Invalid Request"}}
        key=message.get("id")
        if key is None:
            return None
        try:
            method=message.get("method")
            if method=="initialize":
                result={"protocolVersion":"2025-06-18","capabilities":{"tools":{}},
                    "serverInfo":{"name":"synlove-terminal-connection","version":"2.1.0"}}
            elif method=="ping":
                result={}
            elif method=="tools/list":
                result={"tools":self.list_tools()}
            elif method=="tools/call":
                params=message.get("params") or {}
                args=params.get("arguments") or {}
                if not isinstance(params,dict) or not isinstance(args,dict):
                    raise ValueError("工具参数必须为对象")
                name=params.get("name")
                if name in ("terminal_devices","remote_cmd_list"):
                    devices=self.device_facts()["devices"]
                    value={"devices":devices,"targets":[{"target":d["id"],"description":d["name"],
                        "enabled":bool(d["enabled"]),"online":d["online"],"capabilities":d["capabilities"]} for d in devices]}
                    value["fileTargets"]=self.files.service.list_targets()
                elif name == "terminal_audio_route":
                    value = AudioRouteTools(self.client).call_tool(args)
                elif name == "terminal_audio_reply":
                    value = AudioRouteTools(self.client).reply_audio(args)
                elif name in {tool["name"] for tool in self.files.list_tools()}:
                    value=self.files.call_tool(name,args)
                elif name=="remote_cmd_probe":
                    value=self.client.execute_command(args["target"],{"type":"probe"})
                elif name=="remote_gui":
                    gui_args={k:v for k,v in args.items() if k not in ("target",)}
                    value=self.client.execute_command(args["target"],{"type":"gui","params":gui_args})
                elif name=="android_ui_tree":
                    self.ensure_gui(args["target"])
                    tree_args={k:v for k,v in args.items() if k not in ("target",)}
                    value=self.client.execute_command(args["target"],{"type":"tree","params":tree_args})
                elif name=="android_gui_action":
                    self.ensure_gui(args["target"])
                    action_args={k:v for k,v in args.items() if k not in ("target",)}
                    value=self.client.execute_command(args["target"],{"type":"gui","params":action_args})
                elif name=="android_screen_capture":
                    self.ensure_gui(args["target"])
                    capture_args={k:v for k,v in args.items() if k not in ("target",)}
                    value=self.client.execute_command(args["target"],{"type":"screen_capture","params":capture_args})
                    if isinstance(value,dict) and value.get("dataBase64"):
                        meta={k:v for k,v in value.items() if k!="dataBase64"}
                        return {"jsonrpc":"2.0","id":key,"result":{"isError":False,"content":[
                            {"type":"image","data":value["dataBase64"],"mimeType":"image/jpeg"},
                            {"type":"text","text":json.dumps(meta,ensure_ascii=False)}]}}
                elif name=="android_tap":
                    self.ensure_gui(args["target"])
                    value=self.client.execute_command(args["target"],{"type":"gui","params":{
                        "action":"tap","x":args["x"],"y":args["y"],
                        "durationMs":args.get("durationMs",60)}})
                elif name=="android_swipe":
                    self.ensure_gui(args["target"])
                    value=self.client.execute_command(args["target"],{"type":"gui","params":{
                        "action":"swipe","x":args["x"],"y":args["y"],"x2":args["x2"],"y2":args["y2"],
                        "durationMs":args.get("durationMs",300)}})
                elif name=="android_media_push":
                    value=self.client.execute_command(args["target"],{"type":"media","params":{
                        "url":args["url"],"kind":args.get("kind","")}},wait_seconds=40)
                elif name=="android_notices":
                    value=self.client.execute_command(args["target"],{"type":"notices","params":{
                        "action":args.get("action","list"),
                        "sinceMinutes":args.get("sinceMinutes",60),
                        "limit":args.get("limit",12)}},wait_seconds=40)
                elif name=="android_media_control":
                    value=self.client.execute_command(args["target"],{"type":"media","params":{
                        "action":args["action"]}},wait_seconds=40)
                elif name=="android_update_status":
                    value=self.client.execute_command(args["target"],{"type":"update","params":{"action":"status"}})
                elif name=="android_install_apk":
                    value=self.client.execute_command(args["target"],{"type":"update","params":{
                        "action":"install","url":args["url"],"sha256":args.get("sha256","")}},wait_seconds=40)
                elif name=="terminal_software_find":
                    value=self.client.execute_command(args["target"],{"type":"software","params":{
                        "name":args["name"]}},wait_seconds=30)
                elif name=="remote_screen_capture":
                    value=ScreenCaptureTransfer(self.client, self.files.service.config.root,
                        device_facts=self.device_facts,
                        server_root=self.project).capture_screen(args["target"])
                elif name=="android_shell":
                    value=self.android_shell(args["target"],args["command"],args.get("timeoutSec",30))
                elif name=="android_unlock":
                    value=self.android_unlock(args["target"])
                elif name=="system_iteration":
                    value=self.system_iteration(args["action"],args.get("round"),args.get("restart",True))
                elif name=="system_rehearsal":
                    value=self.system_rehearsal(args["action"],args.get("scenario"))
                elif name=="remote_cmd_run":
                    timeout=args.get("timeoutSec",30)
                    if type(timeout) is not int or not 1<=timeout<=120:
                        raise ValueError("执行期限须为1至120秒整数")
                    value=self.client.execute_command(args["target"],{"type":"cmd","params":{
                        "command":args["command"],"timeoutSec":timeout}},wait_seconds=125)
                elif name=="terminal_media_play":
                    value=self.terminal_media_play(args["target"],args["path"],args.get("volume"),args.get("song"),
                        args.get("kind"),args.get("duration"))
                elif name=="terminal_music":
                    value=self.client.execute_command(args["target"],{"type":"music","params":{"action":args["action"]}})
                else:
                    raise ValueError("未知终端工具")
                result={"content":[{"type":"text","text":json.dumps(value,ensure_ascii=False)}],
                        "isError":value.get("ok") is False}
            else:
                raise ValueError("不支持的方法")
            return {"jsonrpc":"2.0","id":key,"result":result}
        except Exception as exc:
            error = (str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError)
                     else type(exc).__name__)
            return {"jsonrpc":"2.0","id":key,"result":{"isError":True,
                "content":[{"type":"text","text":json.dumps({"ok":False,
                    "error":"终端请求失败："+error},ensure_ascii=False)}]}}

    def terminal_media_play(self,target,path,volume=None,song=None,kind=None,duration=None):
        """target为设备ID、path为服务器媒体文件；音频/视频/图片（图片转5秒MP4）经 file.stream 直传后本地播放。"""
        file_path=Path(path)
        if not file_path.is_file():
            raise ValueError("服务器媒体文件不存在")
        media_kind=str(kind or "audio").lower()
        seconds=int(duration or (5 if media_kind=="image" else 0))
        if media_kind=="image":
            ffmpeg=os.environ.get("SYNLOVE_FFMPEG") or ""
            if not ffmpeg and os.environ.get("SYNLOVE_FFPLAY"):
                ffmpeg=str(Path(os.environ["SYNLOVE_FFPLAY"]).with_name("ffmpeg.exe"))
            if not ffmpeg or not os.path.isfile(ffmpeg):
                ffmpeg=shutil.which("ffmpeg") or ""
            if not ffmpeg or not os.path.isfile(ffmpeg):
                for _candidate in (r"G:\ffmpeg\ffmpeg-master-latest-win64-gpl\bin\ffmpeg.exe",):
                    if os.path.isfile(_candidate):
                        ffmpeg=_candidate
                        break
            if not os.path.isfile(ffmpeg):
                raise ValueError("服务器缺少 ffmpeg，无法把图片转为5秒视频")
            out=file_path.with_suffix(".mp4")
            result = self.processes.run([ffmpeg,"-y","-loop","1","-i",str(file_path),"-t",str(max(1,seconds or 5)),
                                         "-vf","scale=trunc(iw/2)*2:trunc(ih/2)*2","-pix_fmt","yuv420p","-r","30",str(out)],
                                        cwd=file_path.parent, timeout=90)
            if result.returncode != 0 or not out.is_file():
                raise ValueError("图片转视频失败")
            file_path=out
            media_kind="video"
            seconds=max(1,seconds or 5)
        data=file_path.read_bytes()
        if len(data)>8*1024*1024:
            raise ValueError("媒体超过8MiB；请用较低码率或更小的文件")
        remote="C:\\Users\\Public\\SynLoveMedia\\"+file_path.name
        devices=self.device_facts()["devices"]
        device=next((item for item in devices if item.get("id")==target),{})
        if not device or device.get("online") is not True:
            raise ValueError("目标设备离线")
        if "file.stream" not in (device.get("capabilities") or []):
            raise ValueError("目标设备的流式文件通道未连接")
        from terminalService.fileTransfer.StreamFileClient import StreamFileClient
        server_cfg=TerminalServerConfig(self.project).read()

        def clean(value):
            return {k:v for k,v in value.items() if k!="rawData"} if isinstance(value,dict) else value

        stream=StreamFileClient(server_cfg,
            device_info=lambda ident: self.lookup_device_info(ident))
        try:
            begin=clean(stream.execute_file(target,{"action":"begin","path":remote,"overwrite":True},timeout=60))
            upload_id=begin.get("uploadId") if isinstance(begin,dict) else None
            if not upload_id:
                return {"ok":False,"error":"终端未确认流式上传","detail":begin}
            written=clean(stream.execute_file(target,{"action":"write","uploadId":upload_id,"offset":0},data,timeout=120))
            if isinstance(written,dict) and written.get("ok") is False:
                return written
            committed=clean(stream.execute_file(target,{"action":"commit","uploadId":upload_id,
                "sha256":hashlib.sha256(data).hexdigest(),"overwrite":True},timeout=60))
            if isinstance(committed,dict) and committed.get("ok") is False:
                return committed
        finally:
            stream.close()
        return self.client.execute_command(target,{"type":"music","params":{
            "action":"play_file","path":remote,"kind":media_kind,"duration":seconds,
            "volume":int(volume if volume is not None else 25),"song":song or {}}},wait_seconds=60)

    def android_bridge(self,target):
        """target为设备ID；返回该设备的 adb 路径、串口、网关别名与 PIN，未配置时报错。"""
        devices=self.bridge.get("devices") or {}
        item=devices.get(target) or {}
        adb=self.bridge.get("adb"); gateway=self.bridge.get("gateway")
        serial=item.get("serial"); pin=str(item.get("pin") or "")
        if not (adb and gateway and serial):
            raise ValueError("该设备未配置 adb 桥："+str(target))
        return {"adb":adb,"gateway":gateway,"serial":serial,"pin":pin}

    def android_shell(self,target,command,timeout_sec=30):
        """target为设备ID，command为不带adb前缀的shell命令；返回adb执行结果字典。"""
        profile=self.android_bridge(target)
        try:
            timeout=int(timeout_sec)
        except Exception:
            timeout=30
        timeout=max(1,min(timeout,100))
        final=profile["adb"]+" -s "+profile["serial"]+" shell "+self.single_command(command)
        return self.client.execute_command(profile["gateway"],{"type":"cmd","params":{
            "command":final,"timeoutSec":timeout}},wait_seconds=timeout+12)

    @staticmethod
    def single_command(command):
        """command为要交给手机 sh 的单条命令；含管道或重定向时直接报错，避免被宿主 cmd 截取。"""
        text=str(command).strip()
        if not text:
            raise ValueError("shell 命令不能为空")
        for token in ("|", "&&", "||", ">", "<"):
            if token in text:
                raise ValueError("android_shell 只接受单条命令，请把 " + token + " 拆成多次调用")
        return text

    def ensure_gui(self,target):
        """target为设备ID；设备未上报 gui.control 时重绑无障碍服务并等待恢复，返回是否可用。"""
        try:
            profile=self.android_bridge(target)
        except Exception:
            return False
        bridge=self.bridge
        acc=bridge.get("accessibility") or \
            "com.synlove.androidterminal/com.synlove.androidterminal.AndroidAccessibilityService"
        adb=profile["adb"]+" -s "+profile["serial"]+" shell"
        for _ in range(2):
            try:
                devices=self.device_facts().get("devices", [])
            except Exception:
                return False
            caps=set()
            for item in devices:
                if item.get("id")==target:
                    caps=set(item.get("capabilities") or [])
            if "gui.control" in caps:
                return True
            steps=[adb+" settings put secure accessibility_enabled 0",
                   adb+" settings put secure enabled_accessibility_services null",
                   "powershell -NoProfile -Command Start-Sleep -Seconds 2",
                   adb+" settings put secure enabled_accessibility_services "+acc,
                   adb+" settings put secure accessibility_enabled 1"]
            self.client.execute_command(profile["gateway"],{"type":"cmd","params":{
                "command":" & ".join(steps),"timeoutSec":40}},wait_seconds=60)
            time.sleep(6)
        return True

    def android_unlock(self,target):
        """target为设备ID；锁屏时唤醒并输入PIN解锁，已解锁时直接返回，不输入任何字符。"""
        profile=self.android_bridge(target)
        if not profile["pin"]:
            raise ValueError("该设备未配置解锁PIN")
        adb=profile["adb"]+" -s "+profile["serial"]+" shell"
        probe=self.client.execute_command(profile["gateway"],{"type":"cmd","params":{
            "command":adb+" dumpsys window | findstr isKeyguardShowing","timeoutSec":20}},
            wait_seconds=30)
        before=str(probe.get("stdout") or "")
        if "isKeyguardShowing=false" in before:
            return {"ok":True,"unlocked":True,"before":before.strip(),"after":before.strip(),
                "note":"本来就没有锁屏"}
        sleep="powershell -NoProfile -Command Start-Sleep -Seconds "
        steps=["echo @@wake",adb+" input keyevent 224",sleep+"2",
               "echo @@pin",adb+" input text "+profile["pin"],sleep+"1",
               adb+" input keyevent 66",sleep+"2",
               "echo @@after",adb+" dumpsys window | findstr isKeyguardShowing"]
        value=self.client.execute_command(profile["gateway"],{"type":"cmd","params":{
            "command":" & ".join(steps),"timeoutSec":60}},wait_seconds=75)
        after=str(value.get("stdout") or "")
        value["unlocked"]="isKeyguardShowing=false" in after
        value["before"]=before.strip()
        value["after"]=after.strip()
        return value

    def system_iteration(self,action,round_id=None,restart=True):
        """action为list/apply/discard，round_id为可选轮次，restart为是否重启实例；返回脚本输出。"""
        script=self.iteration_root/str(self.iteration.get("script") or "tools/ApplyIteration.py")
        if not script.is_file():
            raise ValueError("未找到自动迭代脚本："+str(script))
        python=str(self.iteration.get("python") or "")
        if not python:
            candidate=self.iteration_root/".venv/Scripts/python.exe"
            python=str(candidate) if candidate.is_file() else sys.executable
        args=[python,"-X","utf8",str(script)]
        if action=="list":
            args.append("--list")
        elif action=="discard":
            args.append("--discard")
            if round_id: args.append(str(round_id))
        elif action=="apply":
            args.append("--apply")
            if round_id: args.append(str(round_id))
            if restart:
                # 延迟重启：先把结果回给主人，再由分离进程重启，避免切断当前会话。
                args.extend(["--defer-restart","20"])
            else:
                args.append("--no-restart")
        else:
            raise ValueError("action 只能是 list/apply/discard")
        timeout=max(60,min(int(self.iteration.get("timeoutSec") or 900),1800))
        try:
            done=self.processes.run(args,cwd=self.iteration_root,timeout=timeout)
        except TimeoutError:
            return {"ok":False,"action":action,"error":"执行超时","timeoutSec":timeout}
        out=done.stdout.decode("utf-8","replace")
        err=done.stderr.decode("utf-8","replace")
        return {"ok":done.returncode==0,"action":action,"exitCode":done.returncode,
                "stdout":out[-4000:],"stderr":err[-1200:]}

    def system_rehearsal(self,action,scenario=None):
        """action为list/due/run，scenario为可选场景名（如“点外卖”）；返回预演脚本输出。"""
        root=Path(self.rehearsal.get("root") or self.iteration_root).resolve()
        script=root/str(self.rehearsal.get("script") or "tools/RunRehearsal.py")
        if not script.is_file():
            raise ValueError("未找到预演脚本："+str(script))
        python=str(self.rehearsal.get("python") or "")
        if not python:
            candidate=root/".venv/Scripts/python.exe"
            python=str(candidate) if candidate.is_file() else sys.executable
        args=[python,"-X","utf8",str(script)]
        if action=="list":
            args.append("--list")
        elif action=="due":
            args.extend(["--list"])
        elif action=="run":
            args.append("--run")
            if scenario:
                args.append(str(scenario))
        else:
            raise ValueError("action 只能是 list/due/run")
        timeout=max(60,min(int(self.rehearsal.get("timeoutSec") or 300),900))
        try:
            done=self.processes.run(args,cwd=root,timeout=timeout)
        except TimeoutError:
            return {"ok":False,"action":action,"error":"执行超时","timeoutSec":timeout}
        out=done.stdout.decode("utf-8","replace")
        err=done.stderr.decode("utf-8","replace")
        return {"ok":done.returncode==0,"action":action,"exitCode":done.returncode,
                "stdout":out[-3000:],"stderr":err[-800:]}

    def run_stdio(self):
        """无参数；每行一个JSON-RPC，stdout仅用于协议。"""
        for line in sys.stdin:
            try:
                result=self.handle_message(json.loads(line))
                if result:
                    print(json.dumps(result,ensure_ascii=False),flush=True)
            except ValueError:
                continue


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",required=True)
    sys.stdout.reconfigure(encoding="utf-8",errors="replace")
    sys.stderr.reconfigure(encoding="utf-8",errors="replace")
    TerminalMcp(parser.parse_args().config).run_stdio()
