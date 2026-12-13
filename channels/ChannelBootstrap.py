"""功能：Channels发布Core连接器的脱敏启动元数据。
实现：只在所属服务读取凭据；Core仅获取账号指纹和通道代理相对入口。
注册参数：root 为个人智能体工程根目录；默认无其他参数。
"""

from channels.QqCredentials import QqCredentials
from channels.WeixinCredentials import WeixinCredentials
import hashlib


class ChannelBootstrap:
    """Channels 启动配置的唯一装配入口。"""

    def __init__(self, root):
        """root 为工程根目录；保存通道仓储的定位根。"""
        self.root = root

    def snapshot(self):
        """无参数；返回账号元数据，不返回机器人token、clientSecret或上游地址。"""
        config = {"service": "channels", "protocol": 1, "connectorProtocol": 1}
        weixin = WeixinCredentials(self.root).bootstrap()
        if weixin.get("token"):
            config["weixin"] = {"baseURL": "/v1/connectors", "baseURLEnv": "WEIXIN_ILINK_BASE_URL",
                                "tokenEnv": "WEIXIN_ILINK_BOT_TOKEN",
                                "token": hashlib.sha256(weixin["token"].encode()).hexdigest()}
        qq = QqCredentials(self.root).read()
        if qq:
            config["qq"] = {"appId": qq["appId"], "clientSecret": "synlove-channel-proxy",
                            "baseURL": "/v1/connectors"}
        config["retiredCredentialRefs"] = list(dict.fromkeys([
            "WEIXIN_ILINK_BOT_TOKEN", "QQ_BOT_CLIENT_SECRET", *(
                [weixin["tokenEnv"]] if weixin.get("tokenEnv") else [])]))
        return config
