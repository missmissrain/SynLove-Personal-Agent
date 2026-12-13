"""功能：验证新闻浏览器源经真实公共MCP HTTP调用crawler，隔离数据目录与错误传播。
实现：临时监听、真实清单/schema/服务目录、渲染替身；不访问外网或模型。注册参数：无。
"""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.McpHttpClient import McpHttpClient
from kernel.transport.ServiceTransport import ServiceTransport
from pluginService.plugins.crawler.BrowserRuntime import BrowserRuntime
from pluginService.service.PluginService import PluginService
from pluginService.plugins.crawler.WebCollection import WebCollection
from pluginService.plugins.news.sources.BrowserSource import BrowserSource


class NewsBrowserMcpTests(unittest.TestCase):
    """新闻不得自行启动浏览器、跨插件import或写入源码目录。"""

    def setUp(self):
        """无参数；建立真实插件服务和独立服务配置，业务产物只允许在临时目录。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.service = PluginService(Path(__file__).resolve().parents[1], port=0)
        self.thread = threading.Thread(target=self.service.serve_forever, daemon=True)
        self.thread.start()
        for _ in range(500):
            if self.service.server is not None:
                break
            time.sleep(.01)
        self.assertIsNotNone(self.service.server)
        self.base = 'http://127.0.0.1:%d' % self.service.server.server_port
        config = self.root / 'services.json'
        config.write_text(json.dumps({'version': 1, 'services': {
            'plugins': {'baseURL': self.base, 'management': 'external', 'timeoutSeconds': 10}}}), encoding='utf-8')
        self.env = patch.dict(os.environ, {'SYNLOVE_SERVICE_CONFIG': str(config)})
        self.env.start()

    def tearDown(self):
        """无参数；只停止测试创建的HTTP服务并删除临时配置。"""
        self.service.server.shutdown()
        self.thread.join(10)
        self.assertFalse(self.thread.is_alive(), "插件宿主必须完成所属资源回收")
        self.service.server.server_close()
        self.env.stop()
        self.temp.cleanup()

    def test_real_mcp_render_filters_links_without_news_process_or_files(self):
        """无参数；实际目录发现和MCP调用跨插件，过滤链接，新闻调用方不启动进程或落盘。"""
        links = [{'title': '测试新闻', 'url': 'https://example.com/a', 'time': '12:00'},
                 {'title': '', 'url': 'https://example.com/blank'},
                 {'title': '非法链接', 'url': 'javascript:bad'},
                 {'title': '第二条', 'url': 'https://example.com/b'}]
        client = McpHttpClient(self.base + '/mcp')
        self.assertIn('crawler_render', {row['name'] for row in client.tools()})
        with patch.object(WebCollection, 'render_page', return_value=('标题', '正文', links)) as render, \
                patch('kernel.process.ProcessManager.ProcessManager.run', side_effect=AssertionError('新闻不应起进程')):
            result = BrowserSource(self.root).fetch('https://example.com', 4)
        self.assertEqual(result, [{'title': '测试新闻', 'url': 'https://example.com/a', 'time': '12:00'},
                                  {'title': '第二条', 'url': 'https://example.com/b', 'time': ''}])
        render.assert_called_once_with('https://example.com')
        self.assertFalse((self.root / 'runtime').exists())
        self.assertEqual(ServiceCatalog(root=self.root).get_service('plugins')['management'], 'external')
        self.assertEqual(self.service.port, 0)
        self.assertEqual(self.service.host, '127.0.0.1')

    def test_renderer_failure_is_not_empty_success(self):
        """无参数；公共MCP的业务失败必须传播，不能返回空列表假装没有新闻。"""
        with patch.object(WebCollection, 'render_page', side_effect=RuntimeError('fixture renderer failed')):
            with self.assertRaisesRegex(RuntimeError, 'fixture renderer failed'):
                BrowserSource(self.root).fetch('https://example.com', 5)

    def test_owner_browser_health_uses_real_route_and_failure_status(self):
        """无参数；浏览器状态只能由实际插件服务报告，依赖失败返回503且不暴露私有细节。"""
        transport = ServiceTransport({'baseURL': self.base, 'management': 'external', 'timeoutSeconds': 10})
        with patch.object(BrowserRuntime, 'probe', return_value=True) as probe:
            value = json.loads(transport.request('GET', '/health/crawler'))
            self.assertEqual(value, {'ok': True, 'service': 'plugins', 'plugin': 'crawler'})
            probe.assert_called_once()
        with patch.object(BrowserRuntime, 'probe', side_effect=RuntimeError('private fixture detail')):
            with self.assertRaisesRegex(RuntimeError, '503'):
                transport.request('GET', '/health/crawler')

    def test_schema_rejects_invalid_render_limit_before_browser(self):
        """无参数；非法限制和未知字段经统一MCP拒绝，不启动渲染器。"""
        client = McpHttpClient(self.base + '/mcp')
        with patch.object(WebCollection, 'render_page') as render:
            for args in ({'url': 'https://example.com', 'limit': 0},
                         {'url': 'https://example.com', 'limit': True},
                         {'url': 'https://example.com', 'profileDir': 'private'}):
                with self.assertRaises(RuntimeError):
                    client.call_tool('crawler_render', args)
        render.assert_not_called()

    def test_obsolete_script_settings_and_malformed_results_are_explicit(self):
        """无参数；旧路径配置不被静默忽略，无效渲染结构也必须报错。"""
        for name in ('node', 'extractorScript', 'profileDir'):
            with self.assertRaisesRegex(ValueError, 'crawler_render'):
                BrowserSource(self.root, {name: 'old'})
        for value in ({'content': [{'text': '{}'}]}, {'content': [{'text': 'not-json'}]},
                      {'content': [{'text': '{"links":["bad"]}'}]}):
            client = Mock()
            client.call_tool.return_value = value
            with self.assertRaisesRegex(RuntimeError, '结构无效'):
                BrowserSource(self.root, client=client).fetch('https://example.com', 2)

    def test_duplicate_listener_configuration_is_explicitly_rejected(self):
        """无参数；插件应用不再另存监听端口，旧host/port配置必须显式迁到服务目录。"""
        from pluginService.service.PluginServiceApp import PluginServiceApp
        for settings in ({'host': '127.0.0.1'}, {'port': 8830}):
            with self.assertRaisesRegex(ValueError, 'ServiceCatalog'):
                PluginServiceApp(Path(__file__).resolve().parents[1] / 'pluginService', settings=settings)
