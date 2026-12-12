"""功能：向 Core 提供微信与 QQ 的通道启动参数。
实现：调用 Channels 自己的凭据仓储读取现有配置，不让启动器直接打开通道文件。
注册参数：root 为个人智能体工程根目录；默认无其他参数。
"""

from channels.QqCredentials import QqCredentials
from channels.WeixinCredentials import WeixinCredentials


class ChannelBootstrap:
    """Channels 启动配置的唯一装配入口。"""

    def __init__(self, root):
        """root 为工程根目录；保存通道仓储的定位根。"""
        self.root = root

    def merge(self, config):
        """config 为 Models 返回的启动配置；补入微信与 QQ 的通道字段。"""
        weixin = WeixinCredentials(self.root).bootstrap()
        if weixin:
            config["weixin"] = weixin
        qq = QqCredentials(self.root).read()
        if qq:
            config["qq"] = qq
        return config
