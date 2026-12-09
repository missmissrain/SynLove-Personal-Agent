"""功能：crawler 插件唯一业务实现，提供 RSS/Atom 和网页正文。
实现：抓取统一交给 HttpText；本插件只做动作分发、解析和正文整理。
注册参数：root 可省略；config 可指定 rsshub，未指定时读取 ServiceCatalog.rsshub；timeoutSeconds 默认20。
"""
import re
import socket
import ssl
from pathlib import Path
from kernel.transport.HttpText import HttpText
from kernel.registry.ServiceCatalog import ServiceCatalog


class Plugin:
    """网页和订阅源共用的业务入口。"""

    name = "crawler"

    description = "网络爬虫：RSSHub 订阅源（feed）与网页正文（fetch）"

    def __init__(self, root=None, config=None):
        """root 保留宿主构造契约；config 为服务端配置，不能从请求 payload 覆盖。"""
        data = config or {}
        self.root = Path(root) if root else Path(__file__).resolve().parents[3]
        if data.get("rsshub"):
            self.rsshub = str(data["rsshub"]).rstrip("/")
        else:
            catalog_path = self.root / "config" / "serviceConfig.json"
            if catalog_path.is_file():
                catalog = ServiceCatalog(str(catalog_path))
                self.rsshub = str(catalog.get_service("rsshub")["baseURL"]).rstrip("/")
            else:
                port = ServiceCatalog.DEFAULTS["rsshub"]["port"]
                self.rsshub = f"http://127.0.0.1:{port}"
        self.http = HttpText(data.get("timeoutSeconds") or 20)

    def capabilities(self):
        """无参数；返回本插件能力名。"""
        return ["crawler"]

    def health(self):
        """无参数；由所属服务验证浏览器依赖，不推理、不采集网页。"""
        from pluginService.plugins.crawler.BrowserRuntime import BrowserRuntime
        return BrowserRuntime.probe()

    def handle(self, action, payload):
        """action 为 raw/feed/fetch；payload 为动作参数，返回 HTML 或结构化结果。"""
        if action == "render":
            limit = payload.get("limit", 200)
            if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
                raise ValueError("limit必须为1至200的整数")
            from pluginService.plugins.crawler.WebCollection import WebCollection
            title, text, links = WebCollection(self.root).render_page(str(payload.get("url") or ""))
            return {"title": title[:500], "text": text, "links": links[:limit]}
        if action == "raw":
            return self._fetch_raw(payload)
        if action == "feed":
            target = str(payload.get("route") or "").strip()
            if not target:
                raise ValueError("feed 需要 route")
            local = not target.startswith(("http://", "https://"))
            target = self.rsshub + "/" + target.lstrip("/") if local else target
            text = self.http.get(target, trusted_origin=self.rsshub if local else None)
            return {"url": target, "items": self._parse_feed(text, int(payload.get("limit") or 20))}
        if action == "fetch":
            url = str(payload.get("url") or "").strip()
            text = self.http.get(url)
            limit = int(payload.get("maxChars") or 20000)
            plain = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S | re.I)
            plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", plain)).strip()
            return {"url": url, "chars": len(plain), "text": plain[:limit], "truncated": len(plain) > limit}
        raise KeyError("未知动作：" + action)

    def _fetch_raw(self, payload):
        """payload为URL、mode及summarize；默认HTTP，浏览器复用受限渲染并对网络错误脱敏。"""
        mode = payload.get("mode", "http")
        if mode not in ("http", "browser"):
            raise ValueError("mode只允许http或browser")
        try:
            url = str(payload.get("url", ""))
            if mode == "browser":
                from pluginService.plugins.crawler.WebCollection import WebCollection
                return WebCollection(self.root).collect(url, payload.get("summarize", True))
            return self.http.get(url)[:30000]
        except ssl.SSLCertVerificationError:
            raise RuntimeError("网页抓取失败：目标站点TLS证书链未通过校验；没有关闭证书校验") from None
        except TimeoutError:
            raise RuntimeError("网页抓取失败：访问目标站点超时") from None
        except socket.gaierror:
            raise RuntimeError("网页抓取失败：目标站点DNS解析失败") from None
        except ValueError:
            raise
        except Exception as error:
            raise RuntimeError("网页抓取失败：" + type(error).__name__) from None

    def call(self, action, payload):
        """action 和 payload 为旧 HTTP 宿主参数；复用同一业务分发以保留契约。"""
        return self.handle(action, payload)

    def actions(self):
        """无参数；向 HTTP 宿主提供原有动作目录。"""
        return [{"name": "feed", "description": "抓取 RSSHub 路由或公开 RSS 地址",
                 "args": {"route": "路由或完整URL", "limit": "默认20"}},
                {"name": "fetch", "description": "抓取公开网页正文",
                 "args": {"url": "HTTP(S)地址", "maxChars": "默认20000"}}]

    def _parse_feed(self, text, limit):
        """text 为 RSS/Atom；limit 为条数上限，保持标题与链接的结果字段。"""
        items = []
        for block in re.findall(r"<item\b.*?</item>|<entry\b.*?</entry>", text, flags=re.S | re.I):
            title = re.search(r"<title[^>]*>(.*?)</title>", block, flags=re.S | re.I)
            link = re.search(r'<link[^>]*href="([^"]+)"|<link[^>]*>(.*?)</link>', block, flags=re.S | re.I)
            items.append({"title": self._clean(title.group(1) if title else ""),
                          "link": self._clean((link.group(1) or link.group(2)) if link else "")})
            if len(items) >= limit:
                break
        return items

    @staticmethod
    def _clean(value):
        """value 为订阅源字段；移除 CDATA、标签和常见实体。"""
        text = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", value or "", flags=re.S)
        text = re.sub(r"<[^>]+>", "", text)
        return (text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
                .replace("&quot;", '"').strip())
