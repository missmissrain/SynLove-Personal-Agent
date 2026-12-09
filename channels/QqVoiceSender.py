"""功能：QQ 官方机器人语音文件投递适配器。

实现：上传本地音频文件并发送 QQ 语音消息，返回 Channels 可归一化的结构化回执。
注册参数：root 为项目根；secrets_path 为 QQ 凭据文件；timeout 使用固定上传/发送超时。
"""

import base64
from pathlib import Path

from channels.OfficialQqSender import OfficialQqSender
from kernel.transport.HttpJson import JsonHttpClient
from services.QqCredentials import QqCredentials


class QqVoiceSender:
    """QQ 语音文件消息发送器，不负责通知状态持久化。"""

    def __init__(self, root, secrets_path=None):
        """root 为项目根；secrets_path 可覆盖默认 QQ 凭据文件。"""
        self.root = Path(root).resolve()
        self.secrets_path = Path(secrets_path or self.root / "config/secrets.json")

    def push(self, path, target, allow_wakeup=True):
        """path 为本地音频文件；target 为 QQ openid；返回 Channels 可识别回执。"""
        audio = Path(path)
        if not audio.is_file() or audio.stat().st_size == 0:
            raise ValueError("QQ 语音文件不存在或为空")
        qq = QqCredentials(self.root, self.secrets_path).read()
        token = OfficialQqSender.token_for(qq, proxy=True)
        upload = JsonHttpClient("", timeout=60, proxy=True, limit=16 * 1024 * 1024,
                                headers={"Authorization": f"QQBot {token}"})
        info = upload.request_json(
            "POST", f"https://api.bot.qq.com/v2/users/{target}/files",
            {"file_type": 3, "file_data": base64.b64encode(audio.read_bytes()).decode("ascii"),
             "srv_send_msg": False}).get("file_info")
        if not info:
            raise RuntimeError("QQ 上传没有返回 file_info")
        sender = JsonHttpClient("", timeout=30, proxy=True, limit=4 * 1024 * 1024,
                                headers={"Authorization": f"QQBot {token}"})
        result = sender.request_json(
            "POST", f"https://api.bot.qq.com/v2/users/{target}/messages",
            {"content": " ", "msg_type": 7, "media": {"file_info": info}})
        ident = result.get("id")
        if not ident:
            raise RuntimeError("QQ 语音接口没有返回消息 ID")
        return {"ok": True, "state": "delivered", "id": ident, "mode": "voice"}
