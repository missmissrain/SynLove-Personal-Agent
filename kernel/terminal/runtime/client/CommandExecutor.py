"""终端命令执行：按显式能力执行CMD或音乐，不调用模型，不自动重放失败指令。

注册参数player为可选MusicPlayer；shellEnabled默认False，输出保留32KiB，超时最长120秒。
screen_enabled为独立屏幕观察授权，默认False，不由远控开关自动开启。
"""
import os
import base64
import hashlib
import json
import threading
import time
import uuid
from kernel.terminal.runtime.client.TerminalFiles import TerminalFiles
from kernel.terminal.runtime.software.SoftwareLocator import SoftwareLocator
from kernel.terminal.runtime.client.CodingJob import CodingJob
from kernel.terminal.runtime.client.AudioPlayback import AudioPlayback
from kernel.terminal.runtime.client.ScreenObserver import ScreenObserver
from kernel.terminal.runtime.client.ListeningStandby import ListeningStandby
from kernel.terminal.runtime.client.SystemAudioPause import SystemAudioPause
from kernel.process.ProcessLaunch import run_hidden, spawn_merged_piped, wait_for


class CommandExecutor:
    """执行服务器已签名且已登记到本机日志的类型化指令。"""

    def __init__(self,player=None,shell_enabled=False,file_root=None,screen_enabled=False,
                 microphone_enabled=False, microphone_lease_seconds=0, on_wake=None,
                 on_wake_started=None, kws_config=None, coding_root=None):
        """player为音乐实例，shell_enabled为远控授权，file_root为暂存目录，screen_enabled为独立观察授权；
        microphone_enabled为显式麦克风授权，on_wake为句尾回调；
        on_wake_started为KWS命中回调，kws_config为关键词检测配置；
        coding_root为可选的本机编码任务目录，缺省与文件暂存目录一致。"""
        self.player,self.shell_enabled=player,shell_enabled
        self.files=TerminalFiles(file_root) if shell_enabled and file_root is not None else None
        job_root = coding_root or file_root
        self.codex_jobs = CodingJob(job_root, "codex") if shell_enabled and job_root is not None else None
        self.opencode_jobs = CodingJob(job_root, "opencode") if shell_enabled and job_root is not None else None
        self.observer = ScreenObserver(screen_enabled)
        kws = dict(kws_config or {})
        self.audio_pauser = SystemAudioPause(kws.get("pauseSystemAudio", True))
        self.audio = (AudioPlayback(file_root, audio_pauser=self.audio_pauser)
                      if os.name == "nt" and file_root is not None else None)
        self.listening = (ListeningStandby(lease_seconds=microphone_lease_seconds, on_wake=on_wake,
                                           on_wake_started=on_wake_started,
                                           wake_word=kws.get("wakeWord", "欣爱"),
                                           pre_roll_seconds=kws.get("preRollSeconds", 1.2),
                                           silence_seconds=kws.get("silenceSeconds", 0.6),
                                           kws_model_path=kws.get("modelPath", ""),
                                           kws_threshold=kws.get("threshold", 0.5),
                                            kws_cooldown_seconds=kws.get("cooldownSeconds", 1.5),
                                            pause_system_audio=kws.get("pauseSystemAudio", True),
                                            audio_pauser=self.audio_pauser,
                                            asr_url=kws.get("asrURL", ""),
                                            asr_streaming_url=kws.get("asrStreamingURL", ""),
        asr_gateway_url=kws.get("asrGatewayURL", ""),
                                            kws_fallback_asr=kws.get("kwsFallbackAsr", True),
                                            fallback_rms=kws.get("kwsFallbackRms", 180),
                                            cnn_model=kws.get("cnnModel", ""),
                                            cnn_meta=kws.get("cnnMeta", ""),
                                            verify_wake=kws.get("verifyWake", False))
                          if microphone_enabled else None)

    def run_command(self,command):
        """command含type与params；返回真实结果，拒绝未知能力或过期指令。"""
        if time.time()>float(command.get("expiresAt",0)):
            return {"ok":False,"error":"指令已过期，未执行"}
        kind=command.get("type")
        args=command.get("params") or {}
        if kind=="screen_observe":
            return self.observer.run_request(args)
        if kind=="probe":
            return {"ok":True,"protocol":"synlove-terminal-v1"}
        if kind=="audio":
            return (self.audio.run_request(args) if self.audio
                    else {"ok":False,"error":"终端未配置语音播放能力"})
        if kind=="software":
            return (SoftwareLocator().find_software(args.get("name")) if self.shell_enabled
                    else {"ok":False,"error":"终端未开放软件查询能力"})
        if kind=="file":
            return self.files.run_request(args) if self.files else {"ok":False,"error":"终端未开放文件能力"}
        if kind=="codex_job":
            return self.codex_jobs.run_request(args) if self.codex_jobs else {"ok":False,"error":"终端未开放编码能力"}
        if kind=="opencode_job":
            return self.opencode_jobs.run_request(args) if self.opencode_jobs else {"ok":False,"error":"终端未开放编码能力"}
        if kind=="screen_capture":
            return self.capture_screen() if self.files else {"ok":False,"error":"终端未开放截图能力"}
        if kind=="listening_start":
            # 指令的expiresAt只约束服务器队列中的旧命令，不应成为麦克风待命租约。
            return (self.listening.start() if self.listening
                    else {"ok":False,"state":"captureUnavailable","error":"终端未授权麦克风"})
        if kind=="listening_stop":
            return (self.listening.stop() if self.listening
                    else {"ok":True,"state":"stopped"})
        if kind=="listening_status":
            return (self.listening.status() if self.listening
                    else {"ok":True,"state":"stopped"})
        if kind=="music":
            if not self.player:
                return {"ok":False,"error":"终端未配置音乐播放能力"}
            return self.player.execute_request({**args,"requestId":command["id"]})
        if kind!="cmd" or not self.shell_enabled:
            return {"ok":False,"error":"终端未开放该远控能力"}
        text=args.get("command")
        timeout=args.get("timeoutSec",30)
        if not isinstance(text,str) or not text.strip() or len(text)>12000 or "\0" in text:
            raise ValueError("命令格式错误")
        if type(timeout) is not int or not 1<=timeout<=120:
            raise ValueError("命令超时须为1至120秒")
        # Windows 下不能用参数列表：subprocess 会把内层引号转义成 \"，cmd 不认，
        # 结果就是带引号的路径/命令全部报“语法不正确”。必须整体包一层 /s /c "..."。
        argv = 'cmd.exe /d /s /c "' + text + '"' if os.name == "nt" else ["/bin/sh","-c",text]
        process=spawn_merged_piped(argv)
        output=bytearray()
        truncated=[False]

        def collect_output():
            """无参数；持续排空合并输出，超过32KiB仅丢弃后续内容。"""
            while True:
                part=process.stdout.read(1024)
                if not part:
                    break
                remaining=32768-len(output)
                output.extend(part[:max(remaining,0)])
                if len(part)>remaining:
                    truncated[0]=True
        thread=threading.Thread(target=collect_output,daemon=True)
        thread.start()
        timed_out=False
        if not wait_for(process, timeout):
            timed_out=True
            process.kill()
            process.wait(timeout=5)
        thread.join(2)
        try:
            text=bytes(output).decode("utf-8")
        except UnicodeDecodeError:
            text=bytes(output).decode("gb18030",errors="replace")
        return {"ok":not timed_out and process.returncode==0,"exitCode":process.returncode,
            "timedOut":timed_out,"remoteMayStillRun":timed_out,"stdout":text,"truncated":truncated[0]}

    def capture_screen(self):
        """无参数；截取虚拟桌面并返回物理坐标范围、缩放后的 PNG 尺寸及摘要。"""
        if os.name != "nt" or self.files is None:
            return {"ok": False, "error": "当前终端不支持桌面截图"}
        folder = self.files.root / "screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (uuid.uuid4().hex + ".png")
        encoded_path = base64.b64encode(str(path).encode("utf-16-le")).decode("ascii")
        script = (
            "$ErrorActionPreference = 'Stop'; "
            'Add-Type -Name ScreenCaptureNative -Namespace SynLove -MemberDefinition '
            """'[System.Runtime.InteropServices.DllImport("user32.dll")] public static extern bool SetProcessDPIAware();'; """
            "[void][SynLove.ScreenCaptureNative]::SetProcessDPIAware(); "
            "Add-Type -AssemblyName System.Drawing; "
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$p=[Text.Encoding]::Unicode.GetString([Convert]::FromBase64String('" + encoded_path + "')); "
            "$b=[Windows.Forms.SystemInformation]::VirtualScreen; "
            "$raw=New-Object Drawing.Bitmap($b.Width,$b.Height); "
            "$rg=[Drawing.Graphics]::FromImage($raw); "
            "$rg.CopyFromScreen($b.X,$b.Y,0,0,$raw.Size); "
            "$w=[Math]::Min(1280,$raw.Width);$h=[int]($raw.Height*$w/$raw.Width); "
            "$i=New-Object Drawing.Bitmap($w,$h);$g=[Drawing.Graphics]::FromImage($i); "
            "$g.DrawImage($raw,0,0,$w,$h);$i.Save($p,[Drawing.Imaging.ImageFormat]::Png); "
            "$g.Dispose();$rg.Dispose();$i.Dispose();$raw.Dispose(); "
            "@{x=$b.X;y=$b.Y;width=$b.Width;height=$b.Height;imageWidth=$w;imageHeight=$h} | ConvertTo-Json -Compress;"
        )
        process = run_hidden(["powershell.exe", "-NoProfile", "-NonInteractive",
            "-ExecutionPolicy", "Bypass", "-Command", script], capture_output=True, timeout=35)
        if process.returncode != 0 or not path.is_file():
            return {"ok": False, "error": "桌面截图失败"}
        geometry = json.loads(process.stdout)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return {"ok": True, "path": str(path), "bytes": path.stat().st_size,
            "sha256": digest, "format": "png", "geometry": geometry}
