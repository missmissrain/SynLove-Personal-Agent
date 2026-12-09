"""RSSHub 采集源：从本机 RSSHub 拉取 RSS，返回统一新闻条目。

职责：
- 请求 `http://127.0.0.1:1200/<path>`，解析 RSS 的 title/link/pubDate；
- 不启动浏览器、不解析网页；
- 失败抛异常，由主编排统一记录。

注册参数（构造）：base（RSSHub 根地址）、timeout（秒）
"""

import xml.etree.ElementTree as ET

from kernel.transport.HttpText import HttpText

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/122 Safari/537.36"


class RsshubSource:
    """RSSHub RSS 读取器。"""

    def __init__(self, base, timeout=30):
        """base：由 NewsConfig/ServiceCatalog 注入的 RSSHub 地址；timeout：单次请求超时。"""
        if not isinstance(base, str) or not base.strip():
            raise ValueError("RSSHub 地址必须由 ServiceCatalog 注入")
        self.base = str(base).rstrip("/")
        self.client = HttpText(timeout)

    def fetch(self, path, limit=40):
        """拉取一个 RSS 路由，返回 [{title, url, time}]。"""
        url = self.base + ("/" + str(path).lstrip("/"))
        root = ET.fromstring(self.client.get(url, trusted_origin=self.base, raw=True, headers={
            "User-Agent": UA, "Accept": "application/rss+xml, application/xml"}))
        items = []
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            if not title or not link:
                continue
            items.append({"title": title, "url": link, "time": pub})
            if len(items) >= limit:
                break
        return items
