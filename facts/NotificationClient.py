"""功能：通道服务访问Facts通知状态的唯一HTTP客户端，不打开通知库。
注册参数：root为目录解析根，config可注入服务端点；默认消费ServiceCatalog的facts配置。
实现：走ServiceTransport，明确验证服务身份和协议；网络失败不回退本地存储。
"""

import json

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.ServiceTransport import ServiceTransport


class NotificationClient:
    """入队、待接收查询和确认均由Facts持久化。"""

    def __init__(self, root=None, config=None):
        """root为项目根；config为可选服务配置，不接受客户端数据库路径。"""
        self.transport = ServiceTransport(config if config is not None else ServiceCatalog(root=root).get_service('facts'))

    def _request(self, method, suffix='', body=None):
        """method为GET或POST，suffix为固定确认路径，body为协议对象；返回已验证的结构化值。"""
        payload = None if body is None else json.dumps(body, ensure_ascii=False).encode('utf-8')
        result = json.loads(self.transport.request(method, '/facts/notifications' + suffix, payload))
        if result.get('ok') is not True or result.get('service') != 'facts' or result.get('protocol') != 1:
            raise RuntimeError('通知事实协议无效')
        return result['value']

    def enqueue(self, text, key):
        """text为正文，key为稳定业务ID；返回Facts持久化后的通知ID。"""
        return self._request('POST', body={'text': text, 'key': key})['id']

    def pending(self):
        """无参数；返回未接收确认的通知，保持离线重试语义。"""
        return self._request('GET')['items']

    def acknowledge(self, ident):
        """ident为已持久接收的通知ID；不将接收确认描述为平台送达。"""
        if not isinstance(ident, str) or len(ident) != 64 or any(char not in '0123456789abcdef' for char in ident):
            raise ValueError('通知ID无效')
        return self._request('POST', '/' + ident + '/ack', {})
