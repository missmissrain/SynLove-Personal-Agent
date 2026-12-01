"""功能：通道注册表，汇总微信与 QQ 的统一状态，作为唯一对外出口。

注册参数root为主项目路径、config为可选配置（factsURL）；状态统一从 Facts 服务读取。
本类不连接平台、不发消息；外部只调 snapshot()。
"""
import time
from pathlib import Path

from channels.QqChannel import QqChannel
from channels.WeixinChannel import WeixinChannel


class ChannelRegistry:
    """微信与 QQ 的聚合出口。"""

    def __init__(self, root, config=None):
        """root为主项目Path；config可指定 factsURL。"""
        self.root = Path(root)
        config = dict(config or {})
        facts_url = config.get("factsURL") or "http://127.0.0.1:8802"
        self.channels = {
            "weixin": WeixinChannel(self.root, facts_url=facts_url),
            "qq": QqChannel(self.root, facts_url=facts_url),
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
