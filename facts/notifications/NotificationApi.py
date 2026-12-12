"""功能：事实服务的持久通知状态API，统一鉴权、固定路由与仓储装配。
注册参数：root为服务根，config默认读取ServiceCatalog的facts；notificationDatabasePath默认runtime/facts/notifications.sqlite。
实现：密钥按服务配置解析；未配置密钥仅允许回环请求，客户端不能指定数据库路径。
"""

import hmac
import ipaddress
import re
import threading
from pathlib import Path

from facts.notifications.NotificationRepository import NotificationRepository
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.security.ServiceCredential import ServiceCredential


class NotificationApi:
    """只持久化投递状态，不决定目标通道、不发送消息。"""

    def __init__(self, root, config=None):
        """root为所属服务根；config可注入测试配置，路径只从服务配置读取。"""
        self.root = Path(root)
        self.config = config if config is not None else ServiceCatalog(root=root).get_service('facts')
        self.store = None
        self.lock = threading.Lock()

    def repository(self):
        """无参数；认证通过后按所属配置惰性初始化仓储，避免每个请求重复执行建表。"""
        with self.lock:
            if self.store is None:
                self.store = NotificationRepository(self.root / self.config.get(
                    'notificationDatabasePath', 'runtime/facts/notifications.sqlite'))
            return self.store

    def handle(self, method, path, body, authorization, peer):
        """method/path/body为固定协议请求，authorization为请求鉴权，peer为客户端IP；返回状态码和回执。"""
        key = ServiceCredential.resolve_key(self.config)
        if key and not hmac.compare_digest(authorization, 'Bearer ' + key):
            return 401, {'ok': False, 'error': 'unauthorized'}
        if not key and not ipaddress.ip_address(peer).is_loopback:
            return 403, {'ok': False, 'error': 'notification API requires authentication'}
        store = self.repository()
        base = '/v1/facts/notifications'
        try:
            if path == base and method == 'GET':
                value = {'items': store.pending()}
            elif path == base and method == 'POST':
                if not isinstance(body, dict) or set(body) != {'text', 'key'}:
                    raise ValueError('通知入队参数无效')
                value = {'id': store.enqueue(body['text'], body['key']), 'state': 'queued'}
            elif method == 'POST' and re.fullmatch(base + '/[a-f0-9]{64}/ack', path):
                store.acknowledge(path.split('/')[-2])
                value = {'acknowledged': True}
            else:
                return 404, {'ok': False, 'error': 'unknown notification route'}
        except ValueError as error:
            return 400, {'ok': False, 'error': str(error)}
        return 200, {'ok': True, 'service': 'facts', 'protocol': 1, 'value': value}
