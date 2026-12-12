"""功能：读取Windows交互桌面的锁屏、最近输入和前台进程，供静默观察及播音前复核。

注册参数无；不采集键盘内容、窗口标题或剪贴板，不推断用户身份。
无法读取时返回unknown并禁止自动截屏，默认最近输入超过120秒视为不活跃。
"""
import ctypes
import os
import time
from ctypes import wintypes
from kernel.terminal.runtime.client.WindowsAudioState import WindowsAudioState


class DesktopState:
    """提供短期设备使用证据，不能将输入活动当成人脸或身份识别。"""

    def __init__(self):
        """无参数；为只读音频证据创建短期缓存，不改变设备输出。"""
        self.audio = WindowsAudioState()

    def read_state(self):
        """无参数；返回采样时刻、锁屏状态、空闲秒数和前台进程名。"""
        result = {"sampledAt": time.time(), "locked": None, "idleSeconds": None,
                  "foregroundApp": "", "audioPrivate": None}
        if os.name != "nt":
            return result
        result["audio"] = self.audio.read_state()
        result["audioPrivate"] = result["audio"].get("privateOutput")
        user = ctypes.WinDLL("user32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        user.OpenInputDesktop.restype = wintypes.HANDLE
        user.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        user.SwitchDesktop.argtypes = [wintypes.HANDLE]
        user.CloseDesktop.argtypes = [wintypes.HANDLE]
        desk = user.OpenInputDesktop(0, False, 0x0100)
        if not desk:
            result["locked"] = True
            return result
        try:
            result["locked"] = not bool(user.SwitchDesktop(desk))
        finally:
            user.CloseDesktop(desk)
        if result["locked"]:
            return result

        class LastInput(ctypes.Structure):
            """Windows输入时间结构；只读取最后时间，不记录输入内容。"""
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        last = LastInput()
        last.cbSize = ctypes.sizeof(last)
        kernel.GetTickCount.restype = wintypes.DWORD
        if user.GetLastInputInfo(ctypes.byref(last)):
            result["idleSeconds"] = ((kernel.GetTickCount() - last.dwTime) & 0xffffffff) / 1000
        user.GetForegroundWindow.restype = wintypes.HWND
        user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(user.GetForegroundWindow(), ctypes.byref(pid))
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid.value)
        if handle:
            try:
                size = wintypes.DWORD(2048)
                name = ctypes.create_unicode_buffer(size.value)
                if kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
                    result["foregroundApp"] = os.path.basename(name.value).lower()
            finally:
                kernel.CloseHandle(handle)
        if result["foregroundApp"] in ("lockapp.exe", "logonui.exe"):
            result["locked"] = True
        return result
