"""功能：通道服务统一读取与保存微信 iLink 机器人身份和凭据。
实现：只读写 Channels 私有目录；历史模型配置仅由显式迁移入口处理。
注册参数：root 为工程根；私有配置默认位于 config/channels。
"""
import json
import shutil
import time
from pathlib import Path

from kernel.storage.AtomicJson import AtomicJson
from kernel.registry.RuntimePaths import RuntimePaths


class WeixinCredentials:
    """微信凭据的唯一写入入口，保留已有配置和其他通道密钥。"""

    def __init__(self, root):
        """root 为工程根；定位 Channels 私有配置和失效标记。"""
        self.root = Path(root)
        self.config_path = self.root / "config/channels/WeixinConfig.json"
        self.secret_path = self.root / "config/channels/WeixinSecrets.json"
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
        return str(self.bootstrap().get("baseURL") or "https://ilinkai.weixin.qq.com").rstrip("/")

    def bootstrap(self):
        """无参数；读取微信启动字段及 token，供 Core 装配通道连接器。"""
        config = self._read(self.config_path, optional=True).get("weixin", {})
        if not isinstance(config, dict):
            raise ValueError("微信启动配置必须为对象")
        secret = self._read(self.secret_path, optional=True).get("weixin", {})
        if not isinstance(secret, dict):
            raise ValueError("微信密钥配置必须为对象")
        result = dict(config)
        if secret.get("token"):
            result["token"] = secret["token"]
        return result

    def local_tokens(self):
        """无参数；只返回 Channels 私有配置中的现有令牌，最多十个。"""
        tokens = []
        for path in (self.secret_path, self.config_path):
            value = self._read(path, optional=True).get("weixin", {})
            if not isinstance(value, dict):
                raise ValueError("微信凭据必须为对象")
            token = value.get("token")
            if token:
                tokens.append(str(token))
        return list(dict.fromkeys(tokens))[:10]

    def save(self, token, bot_id, user_id="", base_url=None):
        """token/bot_id 为新凭据和身份，user_id/base_url 为附加身份；原子更新并清失效标记。"""
        if not isinstance(token, str) or not token or not isinstance(bot_id, str) or not bot_id:
            raise ValueError("微信扫码凭据不完整")
        current = self.bootstrap()
        had_config = self.config_path.is_file()
        config = self._read(self.config_path, optional=True)
        secrets = self._read(self.secret_path, optional=True)
        original_config = json.loads(json.dumps(config, ensure_ascii=False))
        config["weixin"] = {key: value for key, value in current.items() if key != "token"}
        config["weixin"].pop("token", None)
        config["weixin"].update({"botId": bot_id, "botUserId": str(user_id or "")})
        if base_url:
            config["weixin"]["baseURL"] = str(base_url)
        secrets["weixin"] = {"token": token}
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        backup = self.config_path.with_name("WeixinConfig.json.bak-" + time.strftime("%Y%m%d-%H%M%S"))
        if had_config:
            shutil.copyfile(self.config_path, backup)
        AtomicJson.write(self.config_path, config)
        try:
            AtomicJson.write(self.secret_path, secrets)
        except Exception:
            if had_config:
                AtomicJson.write(self.config_path, original_config)
            else:
                self.config_path.unlink(missing_ok=True)
            # AtomicJson 的第二次写入失败时目标密钥文件保留原字节，避免再次写入掩盖初始错误。
            raise
        self.invalid_path.unlink(missing_ok=True)
        return backup
