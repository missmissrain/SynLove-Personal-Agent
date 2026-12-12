"""功能：Channels 独占读取及保存 QQ 机器人凭据。
实现：只读写 Channels 私有文件；历史路径仅由显式迁移入口处理。
注册参数：root 为项目根；私有文件默认位于 config/channels。
"""
import json
from pathlib import Path

from kernel.storage.AtomicJson import AtomicJson


class QqCredentials:
    """独立保存 QQ 凭据，不读取其他服务的密钥文件。"""

    def __init__(self, root):
        """root 为项目根；定位 Channels 私有凭据文件。"""
        self.path = Path(root) / "config/channels/QqCredentials.json"

    def read(self):
        """无参数；只读取 Channels 专用文件，缺失返回空对象，损坏显式失败。"""
        try:
            return self._fields(json.loads(self.path.read_text(encoding="utf-8-sig")))
        except FileNotFoundError:
            return {}

    @staticmethod
    def _fields(body):
        """body 为凭据对象，返回规范化的两个必填字段。"""
        if not isinstance(body, dict):
            raise ValueError("QQ 凭据参数无效")
        fields = {key: body.get(key) for key in ("appId", "clientSecret")}
        if not all((isinstance(value, str) and value.strip()) or
                   (key == "appId" and type(value) is int and value > 0)
                   for key, value in fields.items()):
            raise ValueError("AppID 和 AppSecret 都要填")
        return {key: str(value).strip() for key, value in fields.items()}

    def save(self, body):
        """body 只包含机器人 AppID 与 AppSecret，整份原子写入。"""
        if not isinstance(body, dict) or set(body) != {"appId", "clientSecret"} or not all(
                isinstance(value, str) for value in body.values()):
            raise ValueError("QQ 凭据参数无效")
        fields = self._fields(body)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        AtomicJson.write(self.path, fields)
        return {"ok": True, "note": "QQ 凭据已保存，重启后端后生效"}
