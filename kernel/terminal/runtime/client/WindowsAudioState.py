"""功能：只读枚举当前可用播放端点，识别默认媒体输出及其蓝牙传输和耳机形态。

注册参数无；默认缓存20秒，不录音、不播放、不切换设备，不返回蓝牙地址或硬件序列号。
通过Windows Core Audio与设备容器关联；读取失败保持未知，不把配对列表当作连接证据。
"""
import ctypes
import os
import struct
import threading
import time
import uuid


class WindowsAudioState:
    """用系统原生接口提供音频先验证据，不需要额外安装Python包。"""

    def __init__(self):
        """无参数；创建本实例缓存及串行锁，限制重复系统查询。"""
        self.lock = threading.Lock()
        self.cached = None
        self.until = 0

    def read_state(self):
        """无参数；返回当前媒体输出及蓝牙耳机证据，异常只返回类型和未知状态。"""
        with self.lock:
            if self.cached is not None and time.monotonic() < self.until:
                return dict(self.cached)
            result = {"sampledAt": time.time(), "available": False,
                      "bluetoothHeadphonesConnected": None, "bluetoothMediaOutput": None,
                      "privateOutput": None, "defaultOutput": None}
            if os.name == "nt":
                try:
                    result.update(self.read_windows())
                except Exception as exc:
                    result["errorType"] = type(exc).__name__
            self.cached, self.until = result, time.monotonic() + 20
            return dict(result)

    def call_com(self, obj, index, types, *args):
        """obj/index为COM接口与虚表位置，types/args为原生参数；负HRESULT抛错。"""
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        func = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[index])
        value = func(obj, *args)
        if value < 0:
            raise OSError("系统音频接口失败")
        return value

    def release_com(self, obj):
        """obj为本次获得的COM引用；释放唯一引用，空指针不处理。"""
        if obj:
            self.call_com(obj, 2, [])

    def read_property(self, store, guid, pid):
        """store/guid/pid指定端点属性；仅解析字符串、整数或GUID，及时释放系统内存。"""
        key = ctypes.create_string_buffer(uuid.UUID(guid).bytes_le + struct.pack("<I", pid))
        value = ctypes.create_string_buffer(24)
        try:
            self.call_com(store, 5, [ctypes.c_void_p, ctypes.c_void_p], key, value)
            kind = struct.unpack_from("<H", value.raw)[0]
            if kind == 31:
                ptr = ctypes.c_void_p.from_buffer(value, 8).value
                return ctypes.wstring_at(ptr) if ptr else ""
            if kind == 19:
                return struct.unpack_from("<I", value.raw, 8)[0]
            if kind == 72:
                ptr = ctypes.c_void_p.from_buffer(value, 8).value
                return uuid.UUID(bytes_le=ctypes.string_at(ptr, 16)).hex if ptr else None
        except OSError:
            return None
        finally:
            self.ole.PropVariantClear(value)
        return None

    def read_container(self, instance):
        """instance为系统设备实例路径；返回容器GUID供内存关联，不对外暴露实例路径。"""
        node = ctypes.c_ulong()
        if self.cm.CM_Locate_DevNodeW(ctypes.byref(node), instance, 0):
            return None
        key = ctypes.create_string_buffer(
            uuid.UUID("8c7ed206-3f8a-4827-b3ab-ae9e1faefc6c").bytes_le + struct.pack("<I", 2))
        kind, size = ctypes.c_ulong(), ctypes.c_ulong(16)
        value = ctypes.create_string_buffer(16)
        if self.cm.CM_Get_DevNode_PropertyW(node, key, ctypes.byref(kind), value,
                                           ctypes.byref(size), 0) == 0 and kind.value == 13:
            return uuid.UUID(bytes_le=value.raw).hex
        return None

    def bluetooth_containers(self):
        """无参数；枚举当前存在的蓝牙设备容器，仅用于关联已经ACTIVE的播放端点。"""
        size = ctypes.c_ulong()
        if self.cm.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), None, 0x100):
            raise OSError("设备列表不可读")
        if size.value > 2 * 1024 * 1024:
            raise ValueError("设备列表超限")
        buffer = ctypes.create_unicode_buffer(max(size.value, 2))
        if self.cm.CM_Get_Device_ID_ListW(None, buffer, len(buffer), 0x100):
            raise OSError("设备列表不可读")
        values = set()
        for instance in buffer[:].split("\0"):
            if instance.upper().startswith(("BTHENUM\\", "BTHHFENUM\\", "BTHLEDEVICE\\", "BTH\\")):
                container = self.read_container(instance)
                if container and container != "0" * 32:
                    values.add(container)
        return values

    def read_endpoint(self, device, bluetooth):
        """device为ACTIVE端点，bluetooth为当前容器集合；返回脱敏显示名、传输和形态。"""
        store = ctypes.c_void_p()
        self.call_com(device, 4, [ctypes.c_ulong, ctypes.c_void_p], 0, ctypes.byref(store))
        try:
            name = self.read_property(store, "a45c254e-df1c-4efd-8020-67d146a850e0", 14) or ""
            shape = self.read_property(store, "1da5d803-d492-4edd-8c23-e0c0ffee7f0e", 0)
            instance = self.read_property(store, "78c34fc8-104a-4aca-9ea4-524d52996e57", 256)
            container = self.read_property(store, "8c7ed206-3f8a-4827-b3ab-ae9e1faefc6c", 2)
            if not container and instance:
                container = self.read_container(instance)
            wireless = (container in bluetooth if container else None)
            if instance and instance.upper().startswith(("BTHENUM\\", "BTHHFENUM\\", "BTHLEDEVICE\\")):
                wireless = True
            return {"name": name[:160], "headphones": shape in (3, 5),
                    "transport": "bluetooth" if wireless is True else "unknown"}
        finally:
            self.release_com(store)

    def read_windows(self):
        """无参数；读取默认媒体输出和所有ACTIVE播放端点，引用在本线程内完整释放。"""
        self.ole = ctypes.WinDLL("ole32")
        self.cm = ctypes.WinDLL("cfgmgr32")
        self.cm.CM_Locate_DevNodeW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong]
        self.cm.CM_Get_Device_ID_List_SizeW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong]
        self.cm.CM_Get_Device_ID_ListW.argtypes = [
            ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
        self.cm.CM_Get_DevNode_PropertyW.argtypes = [
            ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        hr = self.ole.CoInitializeEx(None, 0)
        initialized = hr >= 0
        enum, collection = ctypes.c_void_p(), ctypes.c_void_p()
        try:
            clsid = ctypes.create_string_buffer(uuid.UUID("bcde0395-e52f-467c-8e3d-c4579291692e").bytes_le)
            iid = ctypes.create_string_buffer(uuid.UUID("a95664d2-9614-4f35-a746-de8db63617e6").bytes_le)
            if self.ole.CoCreateInstance(clsid, None, 1, iid, ctypes.byref(enum)) < 0:
                raise OSError("音频枚举器不可用")
            bluetooth = self.bluetooth_containers()
            default, current = ctypes.c_void_p(), None
            try:
                self.call_com(enum, 4, [ctypes.c_int, ctypes.c_int, ctypes.c_void_p],
                              0, 1, ctypes.byref(default))
                current = self.read_endpoint(default, bluetooth)
            except OSError:
                pass
            finally:
                self.release_com(default)
            self.call_com(enum, 3, [ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p],
                          0, 1, ctypes.byref(collection))
            count = ctypes.c_uint()
            self.call_com(collection, 3, [ctypes.c_void_p], ctypes.byref(count))
            connected = False
            uncertain = False
            for index in range(min(count.value, 128)):
                device = ctypes.c_void_p()
                try:
                    self.call_com(collection, 4, [ctypes.c_uint, ctypes.c_void_p],
                                  index, ctypes.byref(device))
                    endpoint = self.read_endpoint(device, bluetooth)
                    if endpoint["headphones"] and endpoint["transport"] == "bluetooth":
                        connected = True
                    elif endpoint["headphones"] and endpoint["transport"] == "unknown":
                        uncertain = True
                finally:
                    self.release_com(device)
            media = bool(current and current["headphones"] and current["transport"] == "bluetooth")
            return {"available": True, "defaultOutput": current,
                    "privateOutput": current["headphones"] if current else None,
                    "bluetoothMediaOutput": True if media else None,
                    "bluetoothHeadphonesConnected": True if connected else (None if uncertain else False)}
        finally:
            self.release_com(collection)
            self.release_com(enum)
            if initialized:
                self.ole.CoUninitialize()
