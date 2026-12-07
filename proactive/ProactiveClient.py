"""功能：通道层访问主动服务开口状态和路由复核的唯一客户端。
实现：地址取ServiceCatalog，通信走ServiceTransport；不读取预算文件、不在通道内推理。
注册参数：root为配置根，config可注入服务配置；超时取统一目录。
"""
import json

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.ServiceTransport import ServiceTransport
from kernel.transport.HttpJson import path_segment


class ProactiveClient:
    """只消费主动决策接口，不直接访问其状态文件。"""

    def __init__(self, root=None, config=None):
        """root为项目根；config为隔离测试或显式服务配置。"""
        cfg = config if config is not None else ServiceCatalog(root=root).get_service("proactive")
        self.transport = ServiceTransport(cfg)

    def activation(self):
        """无参数；读取主动观察状态和打扰预算快照。"""
        return json.loads(self.transport.request("GET", "/activation"))["value"]

    def activation_route(self, device):
        """device为原观察设备；重新确认播放路由，失败不回落其他设备。"""
        body = json.dumps({"deviceId": str(device)}, ensure_ascii=False).encode("utf-8")
        return json.loads(self.transport.request("POST", "/activation/route", body))["value"]

    def run_job(self, name):
        """name为主动服务已登记任务名；提交一次执行，返回真实接收状态，不重试写操作。"""
        return json.loads(self.transport.request("POST", "/jobs/" + path_segment(name) + "/run", b"{}"))["value"]

    def listening(self, body):
        """body含status/start/stop/refresh动作；只提交给唯一宿主，不在客户端推断或重试写操作。"""
        if not isinstance(body, dict) or body.get('action', 'status') not in ('status', 'start', 'stop', 'refresh'):
            raise ValueError('监听动作无效')
        return json.loads(self.transport.request('POST', '/listening', json.dumps(body).encode('utf-8')))['value']

    def presence(self):
        """无参数；读取宿主经Facts确认的在场结论，缺失返回None，不本地推理。"""
        return json.loads(self.transport.request('GET', '/presence'))['value']

    def audio_route(self, body):
        """body含路由查询、偏好或可信证据；只请求主动宿主，不在通道选择设备或重试写入。"""
        if not isinstance(body, dict):
            raise ValueError('音频路由请求必须为对象')
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        return json.loads(self.transport.request('POST', '/audio/route', data))['value']
