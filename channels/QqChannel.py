"""功能：QQ 通道事实客户端。

实现：通过 Facts HTTP 接口读取 QQ 网关与队列状态，不直接打开租约库或 outbox 文件。
注册参数：root为主项目根目录；事实源只消费唯一服务目录。
"""

from facts.FactsClient import FactsClient


class QqChannel:
    """QQ 通道的 Facts 客户端适配器。"""

    def __init__(self, root):
        """root为主项目根目录标识；只装配HTTP事实客户端，不保留旧队列/租约路径参数。"""
        self.facts = FactsClient(root=root)

    def gateway(self):
        """无参数；返回 Facts 中的 QQ 网关租约状态。"""
        return self.snapshot().get("gateway") or {}

    def snapshot(self):
        """无参数；读取 Facts 服务中的 QQ 通道快照。"""
        return self.facts.channel("qq")
