"""功能：通道调用终端服务的音频播放客户端。
实现：用唯一 TerminalGateway 提交音频指令并查询回执，复用共享分块协议。
注册参数：root 为项目根，gateway 可注入终端网关；默认等待播放回执 180 秒。
"""
from kernel.terminal.AudioPlaybackProtocol import AudioPlaybackProtocol
from kernel.terminal.TerminalGateway import TerminalGateway


class AudioPlaybackClient:
    """只持有终端指令接口，不读取主动观察配置或终端私有数据库。"""

    def __init__(self, root, gateway=None):
        """root 为项目根，gateway 为可注入的统一终端指令客户端。"""
        self.gateway = gateway or TerminalGateway(root)
        self.protocol = AudioPlaybackProtocol(self._enqueue, self.gateway.command_result)

    def _enqueue(self, device, command):
        """device 为目标，command 为带稳定 ID 的音频指令；交统一网关持久入队。"""
        return self.gateway.enqueue(device, command["type"], command["params"], id=command["id"])

    def play_audio(self, target, ident, raw, expires, guard, require_active=False):
        """target/ident/raw 为播放目标与音频；expires/guard 用于播放前再次确认授权。"""
        return self.protocol.route_to(target, ident, raw, not_after=expires,
                                      guard=guard, require_active=require_active)
