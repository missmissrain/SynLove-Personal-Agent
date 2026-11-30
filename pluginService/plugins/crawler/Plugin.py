"""功能：网页采集插件的服务入口——把动作转交给 CrawlerAdapter。

实现：迁移期直接复用既有 CrawlerAdapter.handle，保持抓取策略与安全校验只有一份；
     插件服务只负责发现与分发。迁移完成后本文件可内联实现。
注册参数：root 为仓库根（默认按文件位置推断）；无状态、无缓存。
"""

from pathlib import Path


class Plugin:
    """采集插件的唯一入口；只做参数转发与错误归一。"""

    name = "crawler"

    def __init__(self, root=None):
        """root 为仓库根；不传时按本文件位置推断。"""
        self.root = Path(root).resolve() if root else Path(__file__).resolve().parents[3]

    def capabilities(self):
        """无参数；返回本插件能力名。"""
        return ["crawler"]

    def handle(self, action, payload):
        """action 为动作名（如 fetch）；payload 为参数；返回适配器结果。"""
        from microServices.CrawlerAdapter import CrawlerAdapter
        adapter = CrawlerAdapter(self.root)
        message = dict(payload or {})
        if action and "action" not in message:
            message["action"] = action
        return adapter.handle(message)
