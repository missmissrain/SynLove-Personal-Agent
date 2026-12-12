"""消息网关与人格对话探测。

功能：确认 8805 注册通道、状态、活跃度，并按需提交一条测试消息验证人格回复链路。
注册参数：root 为仓库根，http 为 HttpProbe，settings 为配置；deep 表示是否真的发消息给模型。
默认参数：deep 为 False（只验证网关结构与分发受理）。
"""

import time

from verification.ProbeResult import ProbeResult
from verification.ProbeRunner import ProbeRunner
from kernel.registry.ServiceCatalog import ServiceCatalog


class GatewayProbe:
    """网关通道与人格对话能力。"""

    def __init__(self, root, http, settings, deep=False):
        """root 为仓库根；http 为 HttpProbe；settings 预留；deep 控制是否触发真实回复。"""
        self.root = root
        self.http = http
        self.settings = settings
        self.deep = deep

    def run(self, only=""):
        """only 为可选领域或案例筛选；只执行命中的回调。"""
        return ProbeRunner.run([
            ('gateway-channels', '对话', self._channels),
            ('gateway-activity', '对话', self._activity),
            ('gateway-inbound', '对话', self._reply_case)
        ], only)

    def _base(self):
        """无参数；读取 Channels 服务基地址并去掉版本路径。"""
        base = str(ServiceCatalog(root=self.root).get_service("channels").get("baseURL") or "").rstrip("/")
        return base[:-3] if base.endswith("/v1") else base

    def _channels(self):
        """无参数；检查注册通道与微信连接状态。"""
        status, data, error = self.http.get_json(self._base() + "/v1/status", timeout=10)
        value = (data or {}).get("value") or {}
        channels = ((value.get("channels") or {}).get("channels") or {})
        registered = value.get("registered") or []
        weixin = (channels.get("weixin") or {}).get("connected")
        ok = status == 200 and bool(registered) and weixin is True and value.get("agent") is True
        detail = "通道=%s；微信连接=%s；agent=%s" % (registered, weixin, value.get("agent"))
        return ProbeResult("gateway-channels", "消息通道与微信在线", ok, detail,
                           {"status": status, "weixin": weixin, "error": error}, category="对话")

    def _activity(self):
        """无参数；检查活动流接口可用。"""
        status, data, error = self.http.get_json(self._base() + "/v1/activity", timeout=8)
        ok = status == 200 and isinstance(data, dict)
        return ProbeResult("gateway-activity", "活动流查询", ok, "HTTP %d %s" % (status, error),
                           {"body": str(data)[:160]}, category="对话")

    def _inbound_reply(self):
        """无参数；向 test 通道发一条自检消息，确认人格回复非空。"""
        payload = {"sender": "verify:local", "text": "能力自检：只用一句话回复“自检通过”。"}
        started = time.time()
        status, data, error = self.http.post_json(self._base() + "/v1/inbound/test", payload, timeout=180)
        reply = str((data or {}).get("reply") or "")
        ok = status == 200 and bool((data or {}).get("ok")) and len(reply.strip()) >= 2
        return ProbeResult("gateway-inbound", "测试通道人格回复", ok,
                           "%.1fs 回复=%s" % (time.time() - started, reply[:120]),
                           {"status": status, "reply": reply[:200], "error": error}, category="对话")

    def _reply_case(self):
        """无参数；标准模式不向人格派单，深度模式才调用测试通道。"""
        if self.deep:
            return self._inbound_reply()
        return ProbeResult("gateway-inbound", "测试通道人格回复", False,
                           "需 --deep 才提交模型任务", skipped=True, category="对话")
