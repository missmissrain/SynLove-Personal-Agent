"""功能：QQ 通道事实客户端。

实现：通过 Facts HTTP 接口读取 QQ 网关与队列状态，不直接打开租约库或 outbox 文件。
注册参数：root 为主项目根目录；facts_url 默认 http://127.0.0.1:8802。
"""

from facts.FactsClient import FactsClient


class QqChannel:
    """QQ 通道的 Facts 客户端适配器。"""

    def __init__(self, root, outbox_path=None, lease_path=None, facts_url=None):
        """root 为主项目根目录；兼容旧路径参数但不再读取；facts_url 为事实服务地址。"""
        self.root = root
        self.facts = FactsClient(facts_url or "http://127.0.0.1:8802")

    def gateway(self):
        """无参数；返回 Facts 中的 QQ 网关租约状态。"""
        return self.snapshot().get("gateway") or {}

    def snapshot(self):
        """无参数；读取 Facts 服务中的 QQ 通道快照。"""
        return self.facts.channel("qq")
