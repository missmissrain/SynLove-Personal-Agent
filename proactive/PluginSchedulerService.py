"""功能：主动宿主统一触发提醒与新闻的插件计划，不装配插件或访问其数据库。
实现：目录取端点，公共传输提交一次；只记录接收/跳过/失败，业务完成由插件操作状态确认。
注册参数：root为配置根，registry可注入目录；固定触发reminders和digest，无本地回退。
"""
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.ServiceTransport import ServiceTransport


class PluginSchedulerService:
    """时间触发归主动服务；计划领取、提醒库和执行归所属插件宿主。"""

    def __init__(self, root, registry=None):
        """root为部署根；registry可供测试或统一宿主复用，不在构造时读取业务配置。"""
        self.root, self.registry = Path(root), registry

    def tick(self, name, timeout=None):
        """name 为插件端点，timeout 覆盖配置超时；提交一次并返回接收状态。"""
        try:
            cfg = (self.registry or ServiceCatalog(root=self.root)).get_service("plugins")
            if cfg['management'] == 'disabled':
                return name, {'ok': True, 'state': 'skipped', 'reason': 'disabled'}
            if timeout is not None:
                cfg = {**cfg, 'timeoutSeconds': timeout}
            plugin = "news" if name == "digest" else name
            value = json.loads(ServiceTransport(cfg).request(
                'POST', '/v1/schedule/tick', json.dumps({'plugin': plugin}).encode('utf-8')))
            if not isinstance(value, dict) or value.get('ok') is not True:
                raise RuntimeError('插件未接收调度')
            if isinstance(value.get('key'), str) and value['key']:
                return name, {'ok': True, 'state': 'accepted', 'key': value['key']}
            if value.get('skipped') in ('busy', 'notDue'):
                return name, {'ok': True, 'state': 'skipped', 'reason': value['skipped']}
            raise ValueError('插件调度回执无效')
        except Exception as error:
            logging.getLogger('synlove.proactive').error('%s schedule failed: %s', name, type(error).__name__)
            return name, {'ok': False, 'state': 'failed', 'errorType': type(error).__name__}

    def run_once(self):
        """无参数；并行触发固定两个插件，单个离线不会阻止另一个接收。"""
        with ThreadPoolExecutor(max_workers=2) as pool:
            return dict(pool.map(self.tick, ('reminders', 'digest')))
