"""功能：统一检查Core网页和通用会话入口，平台登录不决定Core就绪。
实现：只经公共HTTP层读取轻量身份，不加载Agent、不请求模型或读取通道私有状态。
注册参数：registry为服务目录；web_port仅供启动器使用显式端口覆盖，默认读取登记。
"""
from kernel.transport.HttpJson import JsonHttpClient


class CoreReadiness:
    """Core自身入口的只读健康判断。"""

    def __init__(self, registry, web_port=None):
        """registry为唯一地址来源，web_port为可选本机网页端口。"""
        self.registry = registry
        self.web_port = web_port

    def snapshot(self):
        """无参数；分别返回网页可达与会话协议就绪，不将微信入口当Core依赖。"""
        core = self.registry.get_service("core")
        primary = self.registry.get_service("primaryAgent")
        web = ("http://127.0.0.1:%d" % self.web_port if self.web_port is not None else core.get("webURL"))
        if not web or not primary.get("baseURL"):
            raise ValueError("Core网页或会话入口未登记")
        result = {"harness": False, "conversation": False}
        try:
            status, body = JsonHttpClient(timeout=1.2).request_response("GET", web, limit=256 * 1024, accept_errors=True)
            # 官方网页启用浏览器认证后返回这一精确挑战；仍须另验同进程Core会话身份。
            challenge = b"dsh web authentication required; reopen the URL printed by dsh web.\n"
            result["harness"] = 200 <= status < 400 or (status == 401 and body == challenge)
        except (OSError, ValueError, RuntimeError):
            pass
        try:
            base = primary["baseURL"].rstrip("/").removesuffix("/v1")
            value = JsonHttpClient(base, timeout=1.2).request_json("GET", "/healthz")
            result["conversation"] = (value.get("ok") is True and value.get("service") == "core-conversation"
                                      and value.get("protocol") == 1)
        except (OSError, ValueError, RuntimeError):
            pass
        return result

    def check_ready(self):
        """无参数；Core两个自身入口均已就绪才返回真，不依赖平台连接状态。"""
        return all(self.snapshot().values())
