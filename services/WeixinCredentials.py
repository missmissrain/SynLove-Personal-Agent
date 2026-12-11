"""功能：通道服务统一读取与保存微信 iLink 机器人身份和凭据。
实现：读取独立模型配置目录，原子保存密钥与身份，失败时恢复原配置。
注册参数：root 为工程根；配置目录由 SYNLOVE_MODEL_CONFIG_DIR 或生产根解析。
"""
import json
import shutil
import time
from pathlib import Path

from kernel.storage.AtomicJson import AtomicJson
from services.ProjectPaths import model_config_dir
from services.RuntimePaths import RuntimePaths


class WeixinCredentials:
    """微信凭据的唯一写入入口，保留已有配置和其他通道密钥。"""

    def __init__(self, root):
        """root 为工程根；定位模型配置与运行目录。"""
        self.root = Path(root)
        directory = model_config_dir(self.root)
        self.config_path = directory / "modelConfig.json"
        self.secret_path = directory / "secrets.json"
        self.invalid_path = RuntimePaths(self.root).home / "weixin-token-invalid.flag"

    def _read(self, path, optional=False):
        """path 为 JSON 配置路径，optional 允许缺失密钥文件；返回对象。"""
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            if optional:
                return {}
            raise
        if not isinstance(value, dict):
            raise ValueError("微信配置必须是 JSON 对象")
        return value

    def base_url(self):
        """无参数；读取已配置的 iLink 接入点，缺省使用官方地址。"""
        return str(self._read(self.config_path).get("weixin", {}).get("baseURL")
                   or "https://ilinkai.weixin.qq.com").rstrip("/")

    def local_tokens(self):
        """无参数；汇集现有密钥、旧配置和 OpenClaw 账号，去重后最多返回十个。"""
        tokens = []
        for path in (self.secret_path, self.config_path):
            try:
                token = self._read(path, optional=True).get("weixin", {}).get("token")
            except (OSError, ValueError, AttributeError):
                token = None
            if token:
                tokens.append(str(token))
        accounts = Path.home() / ".openclaw/openclaw-weixin/accounts"
        if accounts.is_dir():
            for path in sorted(accounts.glob("*.json"), key=lambda item: item.stat().st_mtime,
                               reverse=True)[:10]:
                try:
                    token = self._read(path).get("token")
                    if token:
                        tokens.append(str(token))
                except (OSError, ValueError):
                    continue
        return list(dict.fromkeys(tokens))[:10]

    def save(self, token, bot_id, user_id="", base_url=None):
        """token/bot_id 为新凭据和身份，user_id/base_url 为附加身份；原子更新并清失效标记。"""
        if not isinstance(token, str) or not token or not isinstance(bot_id, str) or not bot_id:
            raise ValueError("微信扫码凭据不完整")
        config = self._read(self.config_path)
        had_secrets = self.secret_path.is_file()
        secrets = self._read(self.secret_path, optional=True)
        original_config = json.loads(json.dumps(config, ensure_ascii=False))
        original_secrets = json.loads(json.dumps(secrets, ensure_ascii=False))
        config["weixin"] = dict(config.get("weixin") or {})
        config["weixin"].pop("token", None)
        config["weixin"].update({"botId": bot_id, "botUserId": str(user_id or "")})
        if base_url:
            config["weixin"]["baseURL"] = str(base_url)
        secrets["weixin"] = {**(secrets.get("weixin") or {}), "token": token}
        backup = self.config_path.with_name("modelConfig.json.bak-" + time.strftime("%Y%m%d-%H%M%S"))
        shutil.copyfile(self.config_path, backup)
        AtomicJson.write(self.config_path, config)
        try:
            AtomicJson.write(self.secret_path, secrets)
        except Exception:
            AtomicJson.write(self.config_path, original_config)
            if had_secrets:
                AtomicJson.write(self.secret_path, original_secrets)
            else:
                self.secret_path.unlink(missing_ok=True)
            raise
        self.invalid_path.unlink(missing_ok=True)
        return backup
