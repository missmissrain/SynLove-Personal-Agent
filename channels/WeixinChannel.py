"""功能：微信通道事实客户端。

实现：通过 Facts HTTP 接口读取微信收发状态，不直接打开微信状态库。
注册参数：root 为主项目根目录；facts_url 默认 http://127.0.0.1:8802；db_path 仅为旧调用兼容参数。
"""

from facts.FactsClient import FactsClient


class WeixinChannel:
    """微信通道的 Facts 客户端适配器。"""

    def __init__(self, root, db_path=None, facts_url=None):
        """root 为主项目根目录；db_path 不再直接读取；facts_url 为事实服务地址。"""
        self.root = root
        self.facts = FactsClient(facts_url or "http://127.0.0.1:8802")

    def snapshot(self):
        """无参数；读取 Facts 服务中的微信通道快照。"""
        return self.facts.channel("weixin")
