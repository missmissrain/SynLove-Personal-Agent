"""微服务健康探测。

功能：按完整登记 URL 确认服务自报健康，鉴权型入口只确认存活，不重建主机或协议。
注册参数：root 为仓库根目录，http 为 HttpProbe，settings 为已加载配置字典。
默认参数：无。
"""

from verification.ProbeResult import ProbeResult
from verification.ProbeRunner import ProbeRunner
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import split_url

# 目录服务 → (中文名, 目录字段, 探测路径, 判定方式)
CATALOG_SERVICES = (
    ("weixin-admin", "注入服务", "channels", "weixinAdminURL", "/", "json-any"),
    ("core-web", "控制台 Web", "core", "webURL", "/", "auth"),
    ("facts", "事实服务", "facts", "baseURL", "/health", "health"),
    ("channels", "消息网关", "channels", "baseURL", "/health", "health"),
    ("voice", "语音网关", "channels", "voiceBaseURL", "/health", "health"),
    ("proactive", "自迭代服务", "proactive", "baseURL", "/health", "health"),
    ("plugins", "插件服务", "plugins", "baseURL", "/health", "health"),
    ("primary-agent", "主人格服务", "primaryAgent", "baseURL", "/health", "health"),
    ("terminal", "终端服务", "terminal", "baseURL", "/health", "health"),
    ("core", "内核管理服务", "core", "baseURL", "/health", "health"),
    ("models", "模型服务", "modelhub", "baseURL", "/health", "health"),
    ("console", "控制台服务", "console", "baseURL", "/health", "health"),
)


class ServiceHealthProbe:
    """微服务存活与自我健康检查。"""

    def __init__(self, root, http, settings):
        """root 为仓库根；http 为 HttpProbe；settings 预留配置。"""
        self.root = root
        self.http = http
        self.settings = settings

    def run(self, only=""):
        """only 为领域或案例筛选；只解析和请求选中的登记，不丢失协议、主机及代理前缀。"""
        return ProbeRunner.run([
            ("service-" + row[0], "微服务", lambda item=row: self._check(item))
            for row in CATALOG_SERVICES
        ], only)

    def _check(self, row):
        """row 为服务登记描述；使用完整地址请求，单个配置或网络故障独立失败。"""
        ident, url, title, mode = self._endpoint(row)
        status, data, error = self.http.get_json(url, timeout=6)
        ok, detail = self._judge(mode, status, data, error)
        return ProbeResult("service-" + ident, title, ok, detail,
                           {"status": status}, category="微服务")

    def _services(self):
        """无参数；列出完整登记地址，仅供清单核对，执行使用惰性单案例入口。"""
        return [self._endpoint(row) for row in CATALOG_SERVICES]

    def _endpoint(self, row):
        """row 为登记项；保留完整 URL，只剥离 API 根末尾的 /v1。"""
        ident, title, service, field, path, mode = row
        config = ServiceCatalog(root=self.root).get_service(service)
        raw = str(config.get(field) or "").rstrip("/")
        if field == "baseURL":
            raw = raw.removesuffix("/v1")
        parsed = split_url(raw)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("健康地址必须是无内嵌凭据的 HTTP(S) 根地址")
        return ident, raw + path, title, mode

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
