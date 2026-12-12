"""功能：Channels 独占读取及保存 QQ 机器人凭据。
实现：新写入落到 Channels 私有目录，读取时兼容历史模型配置目录与项目配置。
注册参数：root 为项目根；legacy 为可选历史凭据文件。
"""
import json
from pathlib import Path

from kernel.storage.AtomicJson import AtomicJson
from services.ProjectPaths import model_config_dir


class QqCredentials:
    """独立保存 QQ 凭据，兼容原 secrets.json 的 QQ 段。"""

    def __init__(self, root, legacy=None):
        """root 为项目根；legacy 为历史文件；定位私有凭据及旧部署路径。"""
        self.legacy = Path(legacy) if legacy else Path(root) / "config/secrets.json"
        self.path = Path(root) / "config/channels/QqCredentials.json"
        try:
            directory = model_config_dir(root)
        except FileNotFoundError:
            directory = self.legacy.parent
        self.old_path = directory / "qqCredentials.json"
        self.old_secret = directory / "secrets.json"

    def read(self):
        """读取专用文件，未迁移时按既有配置路径读取。"""
        try:
            return self._fields(json.loads(self.path.read_text(encoding="utf-8-sig")))
        except FileNotFoundError:
            pass
        try:
            return self._fields(json.loads(self.old_path.read_text(encoding="utf-8-sig")))
        except FileNotFoundError:
            pass
        for path in dict.fromkeys((self.old_secret, self.legacy)):
            try:
                return self._fields(json.loads(path.read_text(encoding="utf-8-sig")).get("qq"))
            except (OSError, ValueError, AttributeError):
                continue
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
