"""功能：终端音频分块投送的唯一协议编排。
实现：持久指令按固定 ID 入队、逐块确认、播放前检查有效期与路由、等待真实播放回执。
注册参数：queue_command 为设备指令入队函数，command_result 为指令回执查询函数；分块默认 16 KiB，整轮默认 180 秒。
"""
import base64
import hashlib
import logging
import time
import uuid


class AudioPlaybackProtocol:
    """供终端服务与通道客户端共用相同的音频指令协议。"""

    def __init__(self, queue_command, command_result):
        """queue_command 接收设备和指令，command_result 接收指令 ID 并返回状态。"""
        self.queue_command = queue_command
        self.command_result = command_result

    def route_to(self, target, ident, raw, not_after=None, guard=None, require_active=True):
        """target/ident/raw 为目标、任务 ID 与音频；not_after/guard 限制上传及播放时机。"""
        if not_after is not None and time.time() >= not_after:
            raise TimeoutError("主动语音已经过期")
        if guard and not guard():
            raise TimeoutError("状态改变，取消主动语音上传")
        deadline = time.monotonic() + 180
        pending = [self._queue_command(target, ident, "begin", {
            "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()
        })]
        for offset in range(0, len(raw), 16384):
            pending.append(self._queue_command(target, ident, "write", {
                "offset": offset, "data": base64.b64encode(raw[offset:offset + 16384]).decode()
            }))
            if len(pending) >= 8:
                for key in pending:
                    self._wait_command(key, deadline)
                pending.clear()
        for key in pending:
            self._wait_command(key, deadline)
        if (not_after is not None and time.time() >= not_after) or (guard and not guard()):
            try:
                self._queue_command(target, ident, "stop", {})
            except (OSError, RuntimeError, ValueError) as error:
                logging.getLogger(__name__).warning("暂存语音清理未入队：%s", type(error).__name__)
            raise TimeoutError("状态改变或主动语音过期，不再播放")
        key = self._queue_command(target, ident, "play",
                                  {} if not_after is None else {
                                      "notAfter": not_after, "requireActive": require_active})
        reply = self._wait_command(key, deadline)
        if reply.get("state") != "played":
            raise RuntimeError("播放设备未确认播完")
        return {"playbackDeviceId": target, "remotePlaybackCompleted": True}

    def _queue_command(self, target, ident, action, args):
        """target/ident/action/args 为目标设备、音频任务、阶段和参数；生成可重复的指令 ID。"""
        key = uuid.uuid5(uuid.NAMESPACE_URL,
                         "synlove-audio:" + ident + ":" + action + ":" + str(args.get("offset", ""))).hex
        self.queue_command(target, {"id": key, "type": "audio",
                                    "params": {"action": action, "audioId": ident, **args}})
        return key

    def _wait_command(self, key, deadline):
        """key 为指令 ID，deadline 为整轮截止时间；仅接受成功的真实终端回执。"""
        while time.monotonic() < deadline:
            value = self.command_result(key)
            if value["state"] == "done":
                result = value.get("result") or {}
                if not result.get("ok"):
                    raise RuntimeError("播放设备执行失败")
                return result
            if value["state"] in ("failed", "cancelled"):
                raise RuntimeError("播放设备执行失败")
            time.sleep(.15)
        raise TimeoutError("播放设备未及时响应")
