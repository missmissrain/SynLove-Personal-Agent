"""功能：适配已登记终端的状态、内存截图及既有QQ和音频通道，不增加公网端口。

注册参数config含设备白名单，root为生产根，client可注入测试；管理地址由 TerminalGateway 登记。
默认只操作明确白名单设备，图像最多2MiB；下载完成后释放终端帧，不保存截图。
"""
import base64
import hashlib
from pathlib import Path
from facts.FactsClient import facts_client
from kernel.terminal.TerminalGateway import TerminalGateway


class ScreenTerminal:
    """把屏幕观察与终端中继协议隔离，未来可替换安卓适配器。"""

    def __init__(self, root, config, client=None):
        """root/config定位白名单，client为测试传输；管理地址交唯一终端网关解析。"""
        self.root = Path(root)
        self.config = config
        self.gateway = TerminalGateway(root, client=client)

    def list_devices(self):
        """无参数；从 Facts 读取设备结论，由上层白名单和能力二次筛选。"""
        return facts_client(root=self.root).devices()["devices"]

    def observe_device(self, device, args):
        """device为白名单终端，args为status/capture/read/release；不执行任意shell。"""
        if device not in self.config["devices"]:
            raise ValueError("设备没有观察授权")
        reply = self.gateway.dispatch(device, "screen_observe", args, wait_seconds=25, nested=True)
        if not reply.get("ok"):
            raise RuntimeError("终端当前无法提供观察")
        return reply

    def observe_audio(self, device):
        """device为已登记采音终端；读取脱敏监听状态，供位置推理判断证据新鲜度。"""
        if device not in self.config["devices"]:
            raise ValueError("设备没有观察授权")
        reply = self.gateway.dispatch(device, "listening_status", wait_seconds=10, nested=True)
        if not reply.get("ok"):
            raise RuntimeError("终端当前无法提供采音状态")
        return reply

    def control_listening(self, device, enabled):
        """device 为配置中的采音终端，enabled 决定启动或停止，返回设备实际确认回执。"""
        allowed = self.config.get("listenDevices") or self.config["devices"]
        if device not in allowed:
            raise ValueError("设备没有监听授权")
        action = "listening_start" if enabled else "listening_stop"
        expected = "armed" if enabled else "stopped"
        reply = self.gateway.dispatch(device, action, wait_seconds=15, nested=True)
        if reply.get("ok") is True:
            state = reply.get("state")
            if state == expected:
                return reply
            if state is None:
                # 安卓端持有独立的本机和远程监听意愿，停止远程后本机可能仍在采音。
                if not enabled or self.observe_audio(device).get("active") is True:
                    return reply
        detail = reply.get("error") or reply.get("reason") or reply.get("state") or "pending"
        raise RuntimeError("终端未确认监听状态：" + str(detail))

    def read_frame(self, device):
        """device为白名单设备；分块校验内存图像并释放，失败不返回残缺帧。"""
        meta = self.observe_device(device, {"action": "capture"})
        try:
            size = meta["bytes"]
            if type(size) is not int or not 100 < size <= 2 * 1024 * 1024:
                raise ValueError("截图超出限制")
            raw = bytearray()
            for offset in range(0, size, 16384):
                part = self.observe_device(device, {"action": "read", "frameId": meta["frameId"],
                                                   "offset": offset})
                data = base64.b64decode(part["data"], validate=True)
                if len(data) != min(16384, size - offset):
                    raise ValueError("截图分块不完整")
                raw.extend(data)
            if hashlib.sha256(raw).hexdigest() != meta["sha256"]:
                raise ValueError("截图摘要不匹配")
            return bytes(raw), meta["state"]
        finally:
            try:
                self.observe_device(device, {"action": "release", "frameId": meta["frameId"]})
            except (OSError, RuntimeError, ValueError):
                pass
