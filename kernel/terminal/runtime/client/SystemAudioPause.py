"""系统音频暂停控制：监听开始时静音默认播放端点，结束时恢复原静音状态。

注册参数enabled默认True；backend可注入pause/resume方法用于测试或安卓音频焦点适配。
Windows使用Core Audio默认渲染端点，不保存音频内容、不改变音量，只保存并恢复原静音状态。
"""
import ctypes
import os
import threading
import uuid


class SystemAudioPause:
    """在语音监听期间隔离系统播放音频，避免播放内容混入录音或语音播报。"""

    def __init__(self, enabled=True, backend=None):
        """enabled控制是否启用；backend可提供pause/resume方法并返回可恢复快照。"""
        self.enabled = bool(enabled)
        self.backend = backend
        self.lock = threading.RLock()
        self.snapshot = None

    def pause(self):
        """无参数；保存默认播放端点的静音状态并暂时静音系统音频。"""
        with self.lock:
            if not self.enabled:
                return {"ok": True, "state": "disabled"}
            if self.snapshot is not None:
                return {"ok": True, "state": "paused", "duplicate": True}
            try:
                self.snapshot = (self.backend.pause() if self.backend is not None
                                 else self._set_mute(True))
                return {"ok": True, "state": "paused"}
            except Exception as error:
                self.snapshot = None
                return {"ok": False, "state": "unavailable",
                        "errorType": type(error).__name__}

    def resume(self):
        """无参数；恢复监听前保存的静音状态，原本静音的设备保持静音。"""
        with self.lock:
            if self.snapshot is None:
                return {"ok": True, "state": "already_resumed"}
            snapshot = self.snapshot
            try:
                if self.backend is not None:
                    self.backend.resume(snapshot)
                else:
                    self._set_mute(bool(snapshot.get("muted", False)))
                self.snapshot = None
                return {"ok": True, "state": "resumed"}
            except Exception as error:
                return {"ok": False, "state": "restoreFailed",
                        "errorType": type(error).__name__}

    def status(self):
        """无参数；返回是否正在隔离系统播放音频，不暴露设备名称或硬件信息。"""
        with self.lock:
            return {"enabled": self.enabled, "paused": self.snapshot is not None}

    def _set_mute(self, muted):
        """muted为目标静音状态；通过Windows Core Audio设置默认渲染端点。"""
        if os.name != "nt":
            raise OSError("当前系统没有Windows Core Audio")
        ole = ctypes.WinDLL("ole32")
        initialized = ole.CoInitializeEx(None, 0) >= 0
        enumerator = device = volume = ctypes.c_void_p()
        try:
            clsid = ctypes.create_string_buffer(
                uuid.UUID("bcde0395-e52f-467c-8e3d-c4579291692e").bytes_le)
            iid_enum = ctypes.create_string_buffer(
                uuid.UUID("a95664d2-9614-4f35-a746-de8db63617e6").bytes_le)
            iid_volume = ctypes.create_string_buffer(
                uuid.UUID("5cdf2c82-841e-4546-9722-0cf74078229a").bytes_le)
            if ole.CoCreateInstance(clsid, None, 1, iid_enum,
                                    ctypes.byref(enumerator)) < 0:
                raise OSError("音频枚举器不可用")
            self._call(enumerator, 4, [ctypes.c_int, ctypes.c_int, ctypes.c_void_p],
                       0, 0, ctypes.byref(device))
            self._call(device, 3,
                       [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p],
                       iid_volume, 23, None, ctypes.byref(volume))
            current = ctypes.c_int()
            self._call(volume, 15, [ctypes.POINTER(ctypes.c_int)],
                       ctypes.byref(current))
            self._call(volume, 14, [ctypes.c_int, ctypes.c_void_p],
                       1 if muted else 0, None)
            return {"muted": bool(current.value)}
        finally:
            self._release(volume)
            self._release(device)
            self._release(enumerator)
            if initialized:
                ole.CoUninitialize()

    def _call(self, obj, index, types, *args):
        """obj/index为COM对象与虚表位置；types和args为原生参数，返回失败时抛错。"""
        table = ctypes.cast(
            obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        func = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, *types)(table[index])
        value = func(obj, *args)
        if value < 0:
            raise OSError("Windows音频接口调用失败")
        return value

    def _release(self, obj):
        """obj为COM接口指针；释放一次引用，空指针不处理。"""
        if obj:
            self._call(obj, 2, [])
