"""功能：QQ语音文件投递适配器，平台上传/发送与文本共用唯一令牌缓存。
实现：只在所属服务读取音频字节，经私有协议管道交QqPlatform，不再独立换取令牌或发送HTTP。
注册参数：root为服务根；音频上限20MiB，目标必须明确指定。
"""
import base64
import uuid
from pathlib import Path

from channels.connectors.ConnectorProcess import ConnectorProcess


class QqVoiceSender:
    """Python语音调用方到统一富媒体协议的适配器。"""

    def __init__(self, root):
        """root为Channels服务根，不读取其他服务凭据。"""
        self.root = Path(root).resolve()

    def push(self, path, target, allow_wakeup=True):
        """path/target为音频文件及QQ用户；语音不采用文本召回，未知发送结果不重复投递。"""
        audio = Path(path)
        if not target or not audio.is_file() or not 0 < audio.stat().st_size <= 20 * 1024 * 1024:
            raise ValueError("QQ语音目标或文件无效")
        reply = ConnectorProcess.for_root(self.root).call("qq.send_media", {
            "target": {"userOpenid": str(target)}, "fileName": audio.name,
            "dataBase64": base64.b64encode(audio.read_bytes()).decode("ascii")}, uuid.uuid4().hex)
        if not reply.get("ok") or not isinstance(reply.get("value"), dict):
            raise RuntimeError("QQ语音协议调用失败")
        value = reply["value"]
        if not value.get("ok") or not value.get("id"):
            raise RuntimeError("QQ语音发送失败：" + str(value.get("error") or "InvalidReply"))
        return {"ok": True, "state": "delivered", "id": value["id"], "mode": "voice"}
