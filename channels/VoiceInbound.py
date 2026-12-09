"""功能：语音通道入站，把一段音频交给语音网关完成识别与回复，不重复实现 ASR。

注册参数baseURL由 ServiceCatalog.channels.voiceBaseURL 注入、timeout为整轮等待秒数；默认走 /v1/voice/turn。
失败抛 RuntimeError；本类不改写音频、不做兜底识别。
"""
import json
import uuid
from pathlib import Path

from kernel.transport.HttpJson import JsonHttpClient
from kernel.registry.ServiceCatalog import ServiceCatalog


class VoiceInbound:
    """语音入站：音频 → 识别 → 主人格 → 回复（由语音网关完成）。"""

    def __init__(self, base_url=None, timeout=180.0, root=None):
        """base_url为可选语音网关地址；root为目录配置根；timeout为整轮等待秒数。"""
        if base_url is None:
            try:
                base_url = ServiceCatalog(root=Path(root) if root else None).get_service("channels")["voiceBaseURL"]
            except (FileNotFoundError, KeyError):
                base_url = ServiceCatalog.DEFAULTS["channels"]["voiceBaseURL"]
        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)

    def transcribe_and_reply(self, audio, session_id="", device_id="", name="input.wav"):
        """audio为音频字节；返回语音网关的整轮结果（含识别文本与回复）。"""
        if not isinstance(audio, (bytes, bytearray)) or not audio:
            raise ValueError("音频为空")
        headers = {"X-Follow-Up": "1",
                   "X-Session-Id": session_id or ("voice-" + uuid.uuid4().hex[:8]),
                   "X-Device-Id": device_id or "local",
                   "X-Audio-Name": name}
        try:
            raw = JsonHttpClient(self.base_url, timeout=self.timeout, limit=32 * 1024 * 1024).request_bytes(
                "POST", "/v1/voice/turn", bytes(audio),
                content_type="application/octet-stream", headers=headers,
                message="语音入站响应过大")
            return json.loads(raw)
        except (OSError, ValueError, RuntimeError) as error:
            raise RuntimeError("语音入站失败：" + type(error).__name__)
