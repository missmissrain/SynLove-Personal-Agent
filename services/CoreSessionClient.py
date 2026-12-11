"""功能：供主动服务读取 Core 所属会话的脱敏复盘素材。
实现：经统一目录和 HTTP 查询固定窗口，调用方不读取 Harness 会话文件。
注册参数：root 为项目根；config 为可选 Core 配置，默认读取 ServiceCatalog。
"""
import json

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import query_path
from kernel.transport.ServiceTransport import ServiceTransport


class CoreSessionClient:
    """Core 会话只读客户端。"""

    def __init__(self, root=None, config=None):
        """root 为调用方项目根；config 为显式 Core 端点，不在构造时读取会话。"""
        self.root, self.config = root, config

    def transcript(self, since_ms, until_ms, max_chars=14000):
        """since_ms/until_ms 为毫秒窗口，max_chars 为正文上限；返回素材或 None。"""
        cfg = self.config if self.config is not None else ServiceCatalog(root=self.root).get_service("core")
        path = query_path("/core/session-transcript", {
            "since": since_ms, "until": until_ms, "max_chars": max_chars})
        reply = json.loads(ServiceTransport(cfg).request("GET", path))
        if reply.get("ok") is not True or "value" not in reply:
            raise RuntimeError("Core 会话响应无效")
        return reply["value"]
