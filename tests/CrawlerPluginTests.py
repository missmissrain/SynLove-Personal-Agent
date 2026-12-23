"""功能：验证统一采集业务和通讯边界，使用假 DNS 与响应，不访问外网。
注册参数：无；覆盖原文、正文、RSS、固定 IP、重定向与体积限制。
"""
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from kernel.transport.HttpText import HttpText
from pluginService.plugins.crawler.Plugin import Plugin


class CrawlerPluginTests(unittest.TestCase):
    """业务保持原结果字段，网络保护只实现一份。"""

    def test_browser_mime_and_raw_bytes_keep_decoding_contract(self):
        """无参数；浏览器取得MIME与正确解码正文，原始字节模式保留编码，旧文本返回不变。"""
        rows = [(2, 1, 6, '', ('93.184.216.34', 443))]
        conn = MagicMock()
        response = conn.getresponse.return_value
        response.status = 200
        raw = '<p>中文</p>'.encode('gb18030')
        response.read.return_value = raw
        response.getheader.return_value = 'text/html; charset=gb18030'
        with patch('socket.getaddrinfo', return_value=rows), patch('http.client.HTTPSConnection', return_value=conn):
            self.assertEqual(HttpText().get('https://example.com', with_headers=True), ('<p>中文</p>', 'text/html'))
            self.assertEqual(HttpText().get('https://example.com', raw=True, with_headers=True), (raw, 'text/html'))
            self.assertEqual(HttpText().get('https://example.com'), '<p>中文</p>')

    def test_raw_and_text_keep_distinct_contracts(self):
        """无参数；原文接口保留标签，正文接口去脚本并报告截断。"""
        plugin = Plugin()
        with patch.object(plugin.http, "get", return_value="<p>Hello world</p><script>bad</script>"):
            self.assertTrue(plugin.handle("raw", {"url": "https://example.com"}).startswith("<p>"))
            value = plugin.handle("fetch", {"url": "https://example.com", "maxChars": 5})
        self.assertEqual(value, {"url": "https://example.com", "chars": 11, "text": "Hello", "truncated": True})

    def test_feed_and_trusted_origin(self):
        """无参数；RSS 与 Atom 解析保留标题链接，仅相对路由可访问配置的内网源。"""
        plugin = Plugin(config={"rsshub": "http://localhost:1200"})
        feed = '<item><title><![CDATA[A &amp; B]]></title><link>https://example.com/a</link></item>'
        with patch.object(plugin.http, "get", return_value=feed) as get:
            result = plugin.handle("feed", {"route": "//hot", "limit": 1})
            get.assert_called_once_with("http://localhost:1200/hot", trusted_origin="http://localhost:1200")
        self.assertEqual(result["items"], [{"title": "A & B", "link": "https://example.com/a",
                                            "snippet": ""}])
        with patch.object(plugin.http, "get", return_value='<entry><title>A</title><link href="https://example.com"/></entry>') as get:
            result = plugin.handle("feed", {"route": "https://example.com/rss"})
            self.assertEqual(get.call_args.kwargs["trusted_origin"], None)
            self.assertEqual(result["items"][0]["link"], "https://example.com")

    def test_relative_feed_requires_registered_rsshub(self):
        """缺少目录配置时相对订阅源明确失败，不能静默连接默认端口。"""
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
                "SYNLOVE_SERVICE_CONFIG": folder + "/missing.json"}):
            plugin = Plugin(root=folder)
            with self.assertRaisesRegex(ValueError, "RSSHub 服务地址未登记"):
                plugin.handle("feed", {"route": "example/feed"})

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
                factory.assert_called_once()
                args, kwargs = factory.call_args
                self.assertEqual(args, ("example.com", 443))
                self.assertEqual(kwargs["timeout"], 30.0)
                self.assertIsNotNone(kwargs["context"])
                with patch("socket.create_connection") as connect:
                    conn._create_connection(("changed", 443), 3)
                    connect.assert_called_once_with(("93.184.216.34", 443), 3, None)
            conn.close.assert_called_once()

    def test_raw_limit_and_browser_private_rejection(self):
        """无参数；保持原文上限，浏览器也在启动前拒绝私网，不能以模式绕过边界。"""
        plugin = Plugin()
        with patch.object(plugin.http, "get", return_value="x" * 30001):
            self.assertEqual(len(plugin.handle("raw", {"url": "https://example.com"})), 30000)
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 443))]), \
                patch("pluginService.plugins.crawler.BrowserRuntime.BrowserRuntime.launch_browser") as launch:
            with self.assertRaisesRegex(ValueError, "内网"):
                plugin.handle("raw", {"url": "https://example.com", "mode": "browser"})
            launch.assert_not_called()

    def test_browser_summary_and_plain_text_share_renderer(self):
        """无参数；显式浏览器调用保留摘要开关，失败不回退HTTP或调用另一个实现。"""
        plugin = Plugin()
        with patch("pluginService.plugins.crawler.WebCollection.WebCollection.collect", return_value="正文") as collect, \
                patch.object(plugin.http, "get") as http:
            for summarize in (True, False):
                self.assertEqual(plugin.handle("raw", {"url": "https://example.com", "mode": "browser",
                                                        "summarize": summarize}), "正文")
                collect.assert_called_with("https://example.com", summarize)
            collect.side_effect = RuntimeError("private browser path")
            with self.assertRaisesRegex(RuntimeError, "网页抓取失败：RuntimeError"):
                plugin.handle("raw", {"url": "https://example.com", "mode": "browser"})
            http.assert_not_called()


if __name__ == "__main__":
    unittest.main()
