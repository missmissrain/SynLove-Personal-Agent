"""功能：向主人格注册语音目标查询与明确授权设置工具。

注册参数client为已鉴权管理客户端；默认仅查询，不自动修改用户路由偏好。
自然语言工具指引独立存于prompts/AudioRouting.md，所有对话通道复用。
"""
from pathlib import Path


class AudioRouteTools:
    """不让模型上传摄像头识别结果或播放任意文件，只允许选择登记设备。"""

    def __init__(self, client):
        """client为TerminalApiClient，不把令牌或路由网关地址返回给模型。"""
        self.client = client

    def list_tools(self):
        """无参数；返回路由管理工具及明确的用户指令与目标校验约束。"""
        text = (Path(__file__).resolve().parents[2] / "prompts/AudioRouting.md").read_text("utf-8")
        return [{"name": "terminal_audio_route", "description": text,
                 "inputSchema": {"type": "object", "properties": {
                     "action": {"type": "string", "enum": ["status", "set", "clear"]},
                     "mode": {"type": "string", "enum": ["auto", "tts", "qq"]},
                     "target": {"type": ["string", "null"], "description": "登记设备ID；null取消固定目标"},
                     "durationSeconds": {"type": "integer", "minimum": 1, "maximum": 2592000,
                                         "description": "授权有效秒数，省略则默认一小时"}},
                     "required": ["action"], "additionalProperties": False}},
                {"name": "terminal_audio_reply",
                 "description": "将简短回复按当前统一音频路由投送，固定音色、每轮独立情绪。"
                 "主人明确要求语音聊天后，文本通道也用本工具说话；先查询terminal_audio_route确认设置。"
                 "一次回复调用一次。无法确定播放设备时通过QQ询问；state=played才是真正播完，"
                 "textQueued仅表示QQ入队。playbackUnavailable表示明确指定设备不可用。"
                 "不能为普通文字偏好擅自开启语音。",
                 "inputSchema": {"type": "object", "properties": {
                     "text": {"type": "string", "minLength": 1, "maxLength": 160},
                     "emotion": {"type": "string", "enum": [
                         "neutral", "happy", "gentle", "concerned", "sad", "excited"]}},
                     "required": ["text", "emotion"], "additionalProperties": False}}]

    def call_tool(self, args):
        """args为模型结构化参数；写操作只在主人明确要求时调用，服务端再次验证。"""
        if (not isinstance(args, dict) or args.get("action") not in ("status", "set", "clear")
                or set(args) - {"action", "mode", "target", "durationSeconds"}):
            raise ValueError("音频路由工具参数无效")
        return self.client.request_json("POST", "/v1/audio/route", args, timeout=70)

    def reply_audio(self, args):
        """args含短正文与情绪；只使用当前路由，等待真实播放结果，不自动重试。"""
        if not isinstance(args, dict) or set(args) - {"text", "emotion"}:
            raise ValueError("语音回复工具参数无效")
        return self.client.request_json("POST", "/v1/audio/route",
                                       {"action": "speak", **args}, timeout=310, require_ok=False)
