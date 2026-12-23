"""功能：有界文本 HTTP 通讯，集中公开地址校验和固定 IP 连接。
实现：检查全部 DNS 结果，TLS 保留原域名，拒绝重定向，响应限 2MiB。
注册参数：timeout 默认 30 秒；trusted_origin 仅供服务配置的 RSSHub 使用。
"""
import http.client
import ipaddress
import ssl
import socket
from email.message import Message
from urllib.parse import urlsplit


class HttpText:
    """公开网页与受信 RSSHub 共用的通讯实现。"""

    def __init__(self, timeout=30):
        """timeout 为请求超时秒数；默认 30。"""
        self.timeout = float(timeout)

    def validate_url(self, value, trusted_origin=None):
        """value 为 URL；仅配置指定的 trusted_origin 可使用私网和非标准端口。"""
        url = urlsplit(value)
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
            raise ValueError("只允许公开HTTP(S)地址")
        port = url.port or (443 if url.scheme == "https" else 80)
        origin = (url.scheme, url.hostname, port)
        trusted = False
        if trusted_origin:
            base = urlsplit(trusted_origin)
            trusted = origin == (base.scheme, base.hostname, base.port or (443 if base.scheme == "https" else 80))
        if not trusted and port not in (80, 443):
            raise ValueError("只允许80和443端口")
        rows = socket.getaddrinfo(url.hostname, port, type=socket.SOCK_STREAM)
        if not rows or (not trusted and any(not ipaddress.ip_address(row[4][0]).is_global for row in rows)):
            raise ValueError("禁止爬取内网和本机地址，或目标没有可用地址")
        return url, rows[0][4][0]

    def get(self, value, trusted_origin=None, headers=None, raw=False, with_headers=False):
        """value为URL；trusted_origin和headers为服务配置；raw保留字节，with_headers附带响应MIME。"""
        url, ip = self.validate_url(value, trusted_origin)
        port = url.port or (443 if url.scheme == "https" else 80)
        kind = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        context = self._tls_context() if url.scheme == "https" else None
        conn = (kind(url.hostname, port, timeout=self.timeout, context=context)
                if context is not None else kind(url.hostname, port, timeout=self.timeout))
        conn._create_connection = lambda address, timeout, source_address=None: socket.create_connection(
            (ip, port), timeout, source_address)
        try:
            target = (url.path or "/") + ("?" + url.query if url.query else "")
            conn.request("GET", target, headers={"User-Agent": "SynLoveCrawler/1.0", **(headers or {})})
            response = conn.getresponse()
            if not 200 <= response.status < 300:
                raise ValueError("网页返回HTTP %s；不自动跟随跳转" % response.status)
            data = response.read(2 * 1024 * 1024 + 1)
            if len(data) > 2 * 1024 * 1024:
                raise ValueError("网页超过2MiB")
            headers = Message()
            headers["Content-Type"] = response.getheader("Content-Type", "")
            value = data if raw else data.decode(headers.get_content_charset() or "utf-8", errors="replace")
            return (value, headers.get_content_type()) if with_headers else value
        finally:
            conn.close()

    @staticmethod
    def _tls_context():
        """无参数；返回保持证书校验的 TLS 上下文，优先使用部署环境的 certifi CA 包。"""
        try:
            import certifi
            return ssl.create_default_context(cafile=certifi.where())
        except (ImportError, OSError, ValueError):
            return ssl.create_default_context()
