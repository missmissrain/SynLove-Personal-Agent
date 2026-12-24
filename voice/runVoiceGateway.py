"""功能：启动独立语音网关兼容入口，供 Windows 计划任务托管 8812 语音服务。
实现：从 ServiceCatalog 读取 channels.voiceBaseURL、ASR/TTS/LLM 与 primaryAgent，统一装配 VoicePipeline；不自行创建模型或数据库。
注册参数：无命令行参数；项目根为本文件上级目录，端点来自 config/serviceConfig.json 与 config/voiceConfig.json。
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.HttpJson import split_url
from voice.primaryAgentClient import PrimaryAgentClient
from voice.voiceGateway import VoiceGateway
from voice.voicePipeline import VoicePipeline
from voice.wakeWordDetector import WakeWordDetector


class VoiceGatewayRunner:
    """独立语音网关入口；保持与消息网关相同的目录和主人格下游。"""

    def __init__(self, root=ROOT):
        """root 为项目根目录；目录内配置决定语音监听端点和下游地址。"""
        self.root = Path(root)
        voice_path = self.root / "config" / "voiceConfig.json"
        if not voice_path.is_file():
            voice_path = self.root / "config" / "voiceConfig.example.json"
        self.registry = ServiceCatalog(root=self.root, voice_path=voice_path)

    def build_gateway(self):
        """无参数；按目录装配语音流水线并返回尚未启动的 HTTP 网关。"""
        endpoint = self.registry.get_service("channels")
        address = split_url(endpoint.get("voiceBaseURL"))
        if address.hostname not in ("127.0.0.1", "localhost") or address.port is None:
            raise ValueError("channels.voiceBaseURL 必须登记为本机回环端口")
        pipeline = VoicePipeline(
            registry=self.registry,
            agent=PrimaryAgentClient(root=self.root),
        )
        voice_cfg = getattr(self.registry, "voice", {}) or {}
        pipeline.detector = WakeWordDetector(voice_cfg.get("wakeWords"), voice_cfg.get("wakeWordAliases"))
        return VoiceGateway(host=address.hostname, port=address.port, pipeline=pipeline)

    def run(self):
        """无参数；启动并持续提供 /health 与 /v1/voice/turn。"""
        self.build_gateway().serve_forever()


if __name__ == "__main__":
    VoiceGatewayRunner().run()
