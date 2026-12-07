"""功能：验证crawler所属浏览器渲染的网络边界、上下文拦截和异常回收。
实现：假Playwright与DNS，不访问外网；真实浏览器另有隔离HTML冒烟。注册参数：无。
"""
import socket
import sys
import types
import unittest
from unittest.mock import Mock, patch

from kernel.transport.HttpText import HttpText
from pluginService.plugins.crawler.BrowserRuntime import BrowserRuntime
from pluginService.plugins.crawler.WebCollection import WebCollection


class WebCollectionTests(unittest.TestCase):
    """渲染只允许同一公共HTTP出口，不让弹窗绕过页面拦截。"""

    def setUp(self):
        """无参数；构造上下文与页面，注入可重复的浏览器协议替身。"""
        self.browser, self.context, self.page = Mock(), Mock(), Mock()
        self.browser.new_context.return_value = self.context
        self.context.new_page.return_value = self.page
        self.page.title.return_value = '测试页面'
        self.page.locator.return_value.inner_text.return_value = '测试正文'
        self.page.locator.return_value.evaluate_all.return_value = [{'title': '测试新闻', 'url': 'https://example.com/news'}]
        module = types.ModuleType('playwright.sync_api')
        manager = Mock()
        manager.__enter__ = Mock(return_value=Mock())
        manager.__exit__ = Mock(return_value=False)
        module.sync_playwright = Mock(return_value=manager)
        self.modules = patch.dict(sys.modules, {'playwright': types.ModuleType('playwright'),
                                              'playwright.sync_api': module})
        self.modules.start()
        self.launch = patch.object(BrowserRuntime, 'launch_browser', return_value=self.browser)
        self.launcher = self.launch.start()

    def tearDown(self):
        """无参数；还原模块与启动器，避免影响其他真实进程测试。"""
        self.launch.stop()
        self.modules.stop()

    @staticmethod
    def dns(host, *args, **kwargs):
        """host为请求域名；只有example.com模拟公网，其余模拟回环地址。"""
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '',
                 ('93.184.216.34' if host == 'example.com' else '127.0.0.1', 443))]

    def route(self, url, method='GET', resource='document'):
        """url/method/resource为假浏览器请求；保留主框架身份以验证导航失败传播。"""
        route = Mock()
        route.request.url, route.request.method, route.request.resource_type = url, method, resource
        route.request.frame = self.page.main_frame
        route.request.is_navigation_request.return_value = True
        return route

    def test_context_interception_uses_public_http_and_closes_browser(self):
        """无参数；公开内容由共同HTTP取回，整个上下文阻断私网、非GET及WebSocket。"""
        def get(value, with_headers=False):
            """value为资源URL；复用真实地址校验，合法资源返回固定文本和MIME。"""
            HttpText().validate_url(value)
            return ('<p>正文</p>', 'text/html')

        with patch('socket.getaddrinfo', side_effect=self.dns), patch.object(HttpText, 'get', side_effect=get) as fetch:
            title, text, links = WebCollection('.').render_page('https://example.com')
            handler = self.context.route.call_args.args[1]
            public = self.route('https://example.com/resource')
            handler(public)
            public.fulfill.assert_called_once_with(status=200, content_type='text/html; charset=utf-8', body='<p>正文</p>')
            private = self.route('http://127.0.0.1/private')
            handler(private)
            private.abort.assert_called_once()
            private.fulfill.assert_not_called()
            post = self.route('https://example.com/post', method='POST')
            handler(post)
            post.abort.assert_called_once()
            self.assertEqual(fetch.call_count, 2)
        self.assertEqual((title, text, len(links)), ('测试页面', '测试正文', 1))
        self.browser.new_context.assert_called_once_with(service_workers='block', accept_downloads=False)
        self.context.route_web_socket.assert_called_once()
        self.browser.close.assert_called_once()

    def test_private_initial_navigation_never_launches_browser(self):
        """无参数；私网主地址在创建浏览器之前被拒绝。"""
        with patch('socket.getaddrinfo', side_effect=self.dns), self.assertRaises(ValueError):
            WebCollection('.').render_page('http://127.0.0.1/private')
        self.launcher.assert_not_called()

    def test_navigation_failure_keeps_http_reason_and_reclaims_browser(self):
        """无参数；导航取数失败保留公共HTTP原因，浏览器仍被关闭。"""
        def navigate(*args, **kwargs):
            """args/kwargs为导航参数；模拟路由失败后浏览器抛出泛化导航异常。"""
            self.context.route.call_args.args[1](self.route('https://example.com'))
            raise RuntimeError('browser navigation failed')

        self.page.goto.side_effect = navigate
        with patch('socket.getaddrinfo', side_effect=self.dns), \
                patch.object(HttpText, 'get', side_effect=ValueError('fixture network denied')):
            with self.assertRaisesRegex(ValueError, 'fixture network denied'):
                WebCollection('.').render_page('https://example.com')
        self.browser.close.assert_called_once()
