"""功能：微信通道事实客户端。

实现：通过 Facts HTTP 接口读取微信收发状态，不直接打开微信状态库。
注册参数：root为主项目根目录；事实源只消费唯一服务目录。
"""

from facts.FactsClient import FactsClient


class WeixinChannel:
    """微信通道的 Facts 客户端适配器。"""

    def __init__(self, root):
        """root为主项目根目录标识；只装配HTTP事实客户端，删除旧数据库路径参数。"""
        self.facts = FactsClient(root=root)

    def snapshot(self):
        """无参数；读取 Facts 服务中的微信通道快照。"""
        return self.facts.channel("weixin")
