"""功能：在本机显式开启后按需截屏，图像只在内存短暂保留并通过签名命令分块读取。

注册参数enabled默认False，state为可注入桌面状态源；截图长边1280、JPEG质量75。
默认锁屏、未知桌面、空闲超过120秒及敏感前台应用不截屏；缓存最多一帧、120秒到期。
"""
import base64
import hashlib
import os
import time
import uuid
from kernel.terminal.runtime.client.DesktopState import DesktopState
from kernel.process.ProcessLaunch import run_hidden


class ScreenObserver:
    """只响应已经验签的状态、捕获、读块和释放请求，不监听键盘。"""

    def __init__(self, enabled=False, state=None):
        """enabled为本机授权，state为状态读取器；授权关闭时所有请求均拒绝。"""
        self.enabled = enabled is True
        self.state = state or DesktopState()
        self.frame = None

    def run_request(self, args):
        """args.action为status/capture/read/release；图片读取上限16KiB，过期帧拒绝。"""
        if not self.enabled:
            return {"ok": False, "error": "本机未开启屏幕观察"}
        if self.frame and time.monotonic() > self.frame["until"]:
            self.frame = None
        action = args.get("action", "status")
        if action == "status":
            return {"ok": True, **self.state.read_state()}
        if action == "capture":
            self.frame = None
            state = self.state.read_state()
            app = state.get("foregroundApp", "").lower()
            if (state.get("locked") is not False or state.get("idleSeconds") is None
                    or state["idleSeconds"] > 120 or any(word in app for word in
                        ("keepass", "1password", "bitwarden", "credential", "logonui"))):
                return {"ok": False, "error": "桌面当前不适合观察"}
            raw = self.capture_frame()
            if not 100 < len(raw) <= 2 * 1024 * 1024 or not raw.startswith(b"\xff\xd8"):
                raise ValueError("截图格式或大小不合规")
            ident = uuid.uuid4().hex
            self.frame = {"id": ident, "raw": raw, "until": time.monotonic() + 120}
            return {"ok": True, "frameId": ident, "bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(), "mime": "image/jpeg", "state": state}
        if action not in ("read", "release"):
            raise ValueError("未知观察动作")
        if not self.frame or args.get("frameId") != self.frame["id"]:
            raise ValueError("帧不存在或已过期")
        if action == "release":
            self.frame = None
            return {"ok": True, "released": True}
        # 捕获后若已锁屏，也停止读块并销毁帧。
        if self.state.read_state().get("locked") is not False:
            self.frame = None
            raise ValueError("桌面已锁定")
        offset = args.get("offset", 0)
        if type(offset) is not int or not 0 <= offset < len(self.frame["raw"]):
            raise ValueError("帧分块偏移无效")
        return {"ok": True, "data": base64.b64encode(
            self.frame["raw"][offset:offset + 16384]).decode("ascii")}

    def capture_frame(self):
        """无参数；使用系统绘图库捕获JPEG至stdout，不写截图文件，不打开可见窗口。"""
        if os.name != "nt":
            raise ValueError("只支持Windows交互桌面")
        script = r"""
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Windows.Forms
$b=[Windows.Forms.SystemInformation]::VirtualScreen
$raw=New-Object Drawing.Bitmap($b.Width,$b.Height)
$g=[Drawing.Graphics]::FromImage($raw)
try {
 $g.CopyFromScreen($b.X,$b.Y,0,0,$raw.Size)
$scale=[Math]::Min(1.0,1280.0/[Math]::Max($b.Width,$b.Height))
 $img=New-Object Drawing.Bitmap([int]($b.Width*$scale),[int]($b.Height*$scale))
 $small=[Drawing.Graphics]::FromImage($img)
 $mem=New-Object IO.MemoryStream
 try {
  $small.DrawImage($raw,0,0,$img.Width,$img.Height)
  $codec=[Drawing.Imaging.ImageCodecInfo]::GetImageEncoders()|Where-Object MimeType -eq 'image/jpeg'
  $p=New-Object Drawing.Imaging.EncoderParameters(1)
  $p.Param[0]=New-Object Drawing.Imaging.EncoderParameter([Drawing.Imaging.Encoder]::Quality,[long]75)
  $img.Save($mem,$codec,$p)
  [Console]::Write([Convert]::ToBase64String($mem.ToArray()))
 } finally {$small.Dispose();$img.Dispose();$mem.Dispose()}
} finally {$g.Dispose();$raw.Dispose()}
"""
        process = run_hidden(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, timeout=20)
        if process.returncode:
            raise RuntimeError("静默截图失败")
        return base64.b64decode(process.stdout.strip(), validate=True)
