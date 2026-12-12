"""功能：新闻浏览器源只调用crawler统一MCP，不启动进程、不创建profile或中间文件。
实现：经ServiceCatalog取得插件服务地址，使用公共McpHttpClient；渲染和网络隔离归crawler。
注册参数：root为配置根；browser_config仅保留timeoutSeconds（默认120）；client可注入测试客户端。
"""
import json

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.McpHttpClient import McpHttpClient
from kernel.security.ServiceCredential import ServiceCredential


class BrowserSource:
    """新闻与采集插件只通过MCP交换结果，不相互导入业务类。"""

    def __init__(self, root, browser_config=None, client=None):
        """root为配置根；browser_config为超时配置；旧脚本/profile路径必须显式迁移。"""
        settings = browser_config or {}
        if not isinstance(settings, dict):
            raise ValueError('browser配置必须为对象')
        if any(name in settings for name in ('node', 'extractorScript', 'profileDir')):
            raise ValueError('新闻浏览器已改经crawler_render MCP，请移除旧node/extractorScript/profileDir配置')
        self.client = client
        if client is None:
            cfg = ServiceCatalog(root=root).get_service('plugins')
            if cfg['management'] == 'disabled':
                raise RuntimeError('插件服务已禁用')
            self.client = McpHttpClient(cfg['baseURL'].rstrip('/') + '/mcp',
                token=ServiceCredential.resolve_key(cfg),
                timeout=min(float(settings.get('timeoutSeconds', 120)), cfg['timeoutSeconds']))

    def fetch(self, url, limit):
        """url为公开列表页，limit为1至200条；拒绝错误MCP回执和无效渲染结构。"""
        limit = max(1, min(int(limit), 200))
        result = self.client.call_tool('crawler_render', {'url': url, 'limit': limit})
        if not isinstance(result, dict):
            raise RuntimeError('crawler_render返回结构无效')
        if result.get('isError'):
            raise RuntimeError('浏览器采集失败：' + str(result.get('content'))[:300])
        try:
            value = json.loads(result['content'][0]['text'])
            links = value['links']
            if not isinstance(links, list) or any(not isinstance(row, dict) for row in links):
                raise ValueError('链接结构无效')
            return [{'title': str(row.get('title') or '').strip(), 'url': str(row.get('url') or ''),
                     'time': str(row.get('time') or '')} for row in links
                    if str(row.get('title') or '').strip() and
                       str(row.get('url') or '').startswith(('https://', 'http://'))][:limit]
        except (KeyError, TypeError, ValueError, IndexError) as error:
            raise RuntimeError('crawler_render返回结构无效') from error
