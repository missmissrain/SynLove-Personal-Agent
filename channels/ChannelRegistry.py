"""功能：通道注册表，汇总微信与 QQ 的统一状态，作为唯一对外出口。

注册参数root为主项目路径；事实地址只消费ServiceCatalog，不再维护通道专属地址配置。
本类不连接平台、不发消息；外部只调 snapshot()。
"""
import time
from pathlib import Path

from channels.QqChannel import QqChannel
from channels.WeixinChannel import WeixinChannel


class ChannelRegistry:
    """微信与 QQ 的聚合出口。"""

    def __init__(self, root):
        """root为主项目Path；装配共享事实客户端，不读通道数据库或独立地址表。"""
        self.root = Path(root)
        self.channels = {
            "weixin": WeixinChannel(self.root),
            "qq": QqChannel(self.root),
        }

    def snapshot(self):
        """无参数；返回所有通道的统一快照。"""
        values = {}
        errors = {}
        for name, channel in self.channels.items():
            try:
                values[name] = channel.snapshot()
            except Exception as error:
                errors[name] = type(error).__name__
                values[name] = {"name": name, "state": "error",
                                "error": type(error).__name__}
        return {"updatedAt": time.time(), "channels": values, "errors": errors}
