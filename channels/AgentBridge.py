"""功能：主人格桥接，把文本回合交给 8813 的既有语音回复接口，不另建推理通道。

注册参数base_url可显式指定；未指定时读取 ServiceCatalog.primaryAgent，timeout为整轮秒数。
返回回复文本；格式不符或网络失败抛 RuntimeError。
"""
import json
from pathlib import Path

from kernel.transport.HttpJson import JsonHttpClient
from kernel.registry.ServiceCatalog import ServiceCatalog


class AgentBridge:
    """文本通道 → 主人格。"""

    def __init__(self, base_url=None, timeout=180.0, root=None):
        """base_url为可选主人格桥地址；root为配置根；timeout为整轮等待秒数。"""
        if base_url is None:
            base_root = Path(root) if root is not None else Path(__file__).resolve().parents[1]
            base_url = ServiceCatalog(root=base_root).get_service("primaryAgent").get("baseURL")
        if not base_url:
            raise ValueError("primaryAgent.baseURL 未登记")
        self.base_url = str(base_url).rstrip("/")
        self.timeout = float(timeout)

    def __call__(self, envelope):
        """envelope为消息；返回回复文本。"""
        body = {"text": envelope.text, "sessionId": envelope.session or "main",
                "channel": envelope.channel, "userId": getattr(envelope, "sender", ""),
                "mode": "text"}
        try:
            value = JsonHttpClient(self.base_url, timeout=self.timeout, limit=2 * 1024 * 1024).request_json(
                "POST", "/v1/voice/reply", body)
        except (OSError, ValueError, RuntimeError) as error:
            raise RuntimeError("主人格不可用：" + type(error).__name__)
        for key in ("reply", "text", "answer"):
            raw = value.get(key)
            if not isinstance(raw, str) or not raw.strip():
                continue
            plain = raw.strip()
            # 语音回合返回的是 {"text":...,"ttsEmotion":...} 字符串；
            # 文本通道只取 text，避免把 JSON 原样发给微信/QQ。
            try:
                parsed = json.loads(plain)
            except ValueError:
                return plain
            if isinstance(parsed, dict) and isinstance(parsed.get("text"), str):
                return parsed["text"]
            return plain
        raise RuntimeError("主人格回复格式无效")
