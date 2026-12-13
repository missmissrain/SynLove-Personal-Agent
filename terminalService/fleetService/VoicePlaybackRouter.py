"""功能：把手机语音回复发送到配置选定的播放终端，采音设备与播放设备独立。

注册参数store为设备命令库、resolver为主动服务的音频路由查询函数。
queue_command必须由终端管理器注入，禁止回退到仓储绕过Facts在线准入。
默认单块16KiB，整段远程派发180秒，只有真实played回执才确认成功，不自动换输出设备。
"""
import time
from kernel.terminal.AudioPlaybackProtocol import AudioPlaybackProtocol



def _still_suitable(route, fresh, keys=("mode", "target", "revision", "reason")):
    """route 为原路由、fresh 为最新路由提供者；一致返回 True，异常或变化返回 False。"""
    def guard():
        """无参数；复核路由是否仍然一致。"""
        try:
            value = fresh()
        except Exception:
            return False
        if not isinstance(value, dict):
            return False
        return all(value.get(key) == route.get(key) for key in keys)
    return guard


class VoicePlaybackRouter:
    """通过已有签名命令和设备能力派发TTS，不开放音频公网地址或执行shell。"""

    def __init__(self, store, queue_command=None, resolver=None):
        """store为持久命令库，queue_command为命令入口，resolver为主动服务路由函数。"""
        if not callable(resolver):
            raise ValueError("语音路由必须由主动服务提供")
        if not callable(queue_command):
            raise ValueError("语音指令必须经终端管理器统一准入")
        self.store = store
        self.queue_command = queue_command
        self.resolver = resolver
        self.protocol = AudioPlaybackProtocol(self.queue_command, store.command_result)

    def route_audio(self, source, ident, raw):
        """source为收音设备、ident为语音任务、raw为WAV；返回播放终端与实际完成状态。"""
        route = self.resolver({"action": "resolve", "source": source, "purpose": "reply",
                               "askIfUncertain": True})["route"]
        if route.get("mode") != "tts":
            return {"audioSuppressed": True, "audioRoute": route}
        target = route["target"]
        if target == source:
            return {"audioRoute": route, "playbackDeviceId": source}
        still_suitable = _still_suitable(
            route, lambda: self.resolver({"action": "resolve", "source": source,
                                          "purpose": "reply"})["route"])
        result = self.route_to(target, ident, raw, not_after=time.time() + 120,
                               guard=still_suitable, require_active=False)
        return {**result, "audioRoute": route}

    def route_to(self, target, ident, raw, not_after=None, guard=None, require_active=True):
        """target为明确输出设备；not_after为主动语句截止秒，guard在入队播放前再次复核状态。"""
        return self.protocol.route_to(target, ident, raw, not_after=not_after,
                                      guard=guard, require_active=require_active)
