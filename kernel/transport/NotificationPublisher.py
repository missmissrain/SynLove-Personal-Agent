"""功能：后台结果统一提交Channels，业务生产者不持有通知数据库。
实现：公共ServiceTransport请求持久入队接口，保留旧业务稳定键；失败不回退本地写库。
注册参数：root为配置根，config可注入端点；默认使用ServiceCatalog的channels配置。
"""

import hashlib
import json
import os
import time

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.ServiceTransport import ServiceTransport


class NotificationPublisher:
    """只有所属服务确认持久入队才返回成功，不等同于用户已收到。"""

    def __init__(self, root=None, config=None):
        """root为配置根；config为可选Channels配置，不接受客户端数据库路径。"""
        self.transport = ServiceTransport(config if config is not None else
                                          ServiceCatalog(root=root).get_service('channels'))

    def push(self, text, event_key=None):
        """text为正文，event_key为业务稳定键；缺省沿用operation或当日新闻正文摘要。"""
        if not isinstance(text, str) or not text.strip():
            raise ValueError('通知正文无效')
        operation = os.environ.get('SYNLOVE_OPERATION_ID')
        key = event_key or ('result:' + operation if operation else
                           'news:' + time.strftime('%Y-%m-%d') + ':' +
                           hashlib.sha256(text.encode()).hexdigest())
        body = json.dumps({'text': text, 'key': key}, ensure_ascii=False).encode('utf-8')
        result = json.loads(self.transport.request('POST', '/notifications', body))
        value = result.get('value', {})
        ident = value.get('id', '')
        if (result.get('ok') is not True or result.get('service') != 'channels' or
                result.get('protocol') != 1 or value.get('ok') is not True or
                value.get('state') != 'queued' or not isinstance(ident, str) or
                ident != hashlib.sha256(key.encode()).hexdigest()):
            raise RuntimeError('Channels持久入队回执无效')
        return {**value, 'detail': '结果已持久入队，等待通道接收'}
