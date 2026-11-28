"""微服务健康探测。

功能：按端口逐个确认欣爱依赖的本地微服务在监听且自报健康，鉴权型服务只确认存活。
注册参数：root 为仓库根目录，http 为 HttpProbe，settings 为已加载配置字典。
默认参数：无。
"""

from verification.ProbeResult import ProbeResult

# 端口 → (中文名, 探测路径, 判定方式)
SERVICES = (
    (3080, "控制台 Web", "/", "auth"),
    (3081, "注入服务", "/", "json-any"),
    (8802, "事实服务", "/health", "health"),
    (8805, "消息网关", "/health", "health"),
    (8812, "语音网关", "/health", "health"),
    (8813, "模型网关", "/health", "health"),
    (8820, "自迭代服务", "/health", "health"),
    (8830, "插件服务", "/health", "health"),
    (17864, "终端服务", "/", "auth"),
    (3425, "Magpie 模型代理", "/", "json-any"),
)


class ServiceHealthProbe:
    """微服务存活与自我健康检查。"""

    def __init__(self, root, http, settings):
        """root 为仓库根；http 为 HttpProbe；settings 预留配置。"""
        self.root = root
        self.http = http
        self.settings = settings

    def run(self):
        """无参数；返回每个端口的 ProbeResult 列表。"""
        results = []
        for port, title, path, mode in SERVICES:
            status, data, error = self.http.get_json("http://127.0.0.1:%d%s" % (port, path), timeout=6)
            ok, detail = self._judge(mode, status, data, error)
            results.append(ProbeResult("service-%d" % port, title, ok, detail,
                                       {"status": status, "body": str(data)[:200]},
                                       category="微服务"))
        return results

    @staticmethod
    def _judge(mode, status, data, error):
        """mode 为判定方式；返回 (是否通过, 说明文本)。"""
        if mode == "auth":
            if status in (401, 403):
                return True, "鉴权生效（HTTP %d），服务存活" % status
            return status == 200, "HTTP %d %s" % (status, error or "")
        if mode == "health":
            if status == 200 and isinstance(data, dict) and data.get("ok") is True:
                return True, "自报健康：%s" % data.get("service", "")
            return False, "HTTP %d %s" % (status, error or str(data)[:120])
        if mode == "json-any":
            # 这些服务的根路径按设计返回 404 + JSON 说明，只要不是 5xx 且能解析出结构化响应即视为存活。
            ok = isinstance(data, dict) and status < 500
            return ok, "HTTP %d 返回结构化响应" % status
        if status == 200 and data is not None:
            return True, "HTTP 200 返回结构化响应"
        return status == 200, "HTTP %d %s" % (status, error or "")
