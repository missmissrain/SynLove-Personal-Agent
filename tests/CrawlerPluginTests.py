"""功能：验证统一采集业务和通讯边界，使用假 DNS 与响应，不访问外网。
注册参数：无；覆盖原文、正文、RSS、固定 IP、重定向与体积限制。
"""
import unittest
from unittest.mock import MagicMock, patch
from kernel.transport.HttpText import HttpText
from pluginService.plugins.crawler.Plugin import Plugin


class CrawlerPluginTests(unittest.TestCase):
    """业务保持原结果字段，网络保护只实现一份。"""

    def test_raw_and_text_keep_distinct_contracts(self):
        """无参数；原文接口保留标签，正文接口去脚本并报告截断。"""
        plugin = Plugin()
        with patch.object(plugin.http, "get", return_value="<p>Hello world</p><script>bad</script>"):
            self.assertTrue(plugin.handle("raw", {"url": "https://example.com"}).startswith("<p>"))
            value = plugin.call("fetch", {"url": "https://example.com", "maxChars": 5})
        self.assertEqual(value, {"url": "https://example.com", "chars": 11, "text": "Hello", "truncated": True})

    def test_feed_and_trusted_origin(self):
        """无参数；RSS 与 Atom 解析保留标题链接，仅相对路由可访问配置的内网源。"""
        plugin = Plugin(config={"rsshub": "http://localhost:1200"})
        feed = '<item><title><![CDATA[A &amp; B]]></title><link>https://example.com/a</link></item>'
        with patch.object(plugin.http, "get", return_value=feed) as get:
            result = plugin.handle("feed", {"route": "//hot", "limit": 1})
            get.assert_called_once_with("http://localhost:1200/hot", trusted_origin="http://localhost:1200")
        self.assertEqual(result["items"], [{"title": "A & B", "link": "https://example.com/a"}])
        with patch.object(plugin.http, "get", return_value='<entry><title>A</title><link href="https://example.com"/></entry>') as get:
            result = plugin.handle("feed", {"route": "https://example.com/rss"})
            self.assertEqual(get.call_args.kwargs["trusted_origin"], None)
            self.assertEqual(result["items"][0]["link"], "https://example.com")

    def test_private_mixed_dns_credentials_and_ports_rejected(self):
        """无参数；多地址中包含私网也拒绝，凭据与非标准端口不能绕过校验。"""
        rows = [(2, 1, 6, "", ("93.184.216.34", 443)), (2, 1, 6, "", ("127.0.0.1", 443))]
        with patch("socket.getaddrinfo", return_value=rows):
            for url in ("https://example.com", "https://a:b@example.com", "http://example.com:1200"):
                with self.assertRaises(ValueError):
                    HttpText().validate_url(url)
            self.assertEqual(HttpText().validate_url("http://example.com:1200/a",
                             trusted_origin="http://example.com:1200")[0].port, 1200)
            with self.assertRaises(ValueError):
                HttpText().validate_url("http://other.com:1200", trusted_origin="http://example.com:1200")

    def test_pinned_ip_tls_name_and_close_on_failures(self):
        """无参数；连接固定到已验证 IP，保留 TLS 域名，拒绝跳转/超限后关闭连接。"""
        rows = [(2, 1, 6, "", ("93.184.216.34", 443))]
        for status, data, fails in ((200, b"hello", False), (302, b"", True),
                                     (200, b"x" * (2 * 1024 * 1024 + 1), True)):
            conn = MagicMock()
            response = conn.getresponse.return_value
            response.status, response.read.return_value = status, data
            response.getheader.return_value = "text/html; charset=utf-8"
            with patch("socket.getaddrinfo", return_value=rows), patch("http.client.HTTPSConnection", return_value=conn) as factory:
                if fails:
                    with self.assertRaises(ValueError):
                        HttpText().get("https://example.com/a?q=1")
                else:
                    self.assertEqual(HttpText().get("https://example.com/a?q=1"), "hello")
                factory.assert_called_once_with("example.com", 443, timeout=30.0)
                with patch("socket.create_connection") as connect:
                    conn._create_connection(("changed", 443), 3)
                    connect.assert_called_once_with(("93.184.216.34", 443), 3, None)
            conn.close.assert_called_once()

    def test_raw_limit_and_browser_rejection(self):
        """无参数；保持旧工具30000字符上限和禁止浏览器模式。"""
        plugin = Plugin()
        with patch.object(plugin.http, "get", return_value="x" * 30001):
            self.assertEqual(len(plugin.handle("raw", {"url": "https://example.com"})), 30000)
        with self.assertRaisesRegex(ValueError, "浏览器"):
            plugin.handle("raw", {"mode": "browser"})


if __name__ == "__main__":
    unittest.main()
