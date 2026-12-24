"""启动三通道消息网关微服务。

功能：只装配通道代码与本仓公共内核；不导入终端设备仓库。
注册参数：无；计划任务 SynLove-MessageGateway 调用。
"""

import threading
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from services.LogBus import bind, capture_stdio, install_excepthook  # noqa: E402
LOG = bind("message", ROOT)
capture_stdio("message", ROOT)
install_excepthook(LOG)
LOG.info("服务启动 runGatewayService.py")
from channels.AgentBridge import AgentBridge  # noqa: E402
from channels.GatewayService import GatewayService  # noqa: E402
from channels.NotificationPuller import NotificationPuller  # noqa: E402
from channels.QqSender import QqSender  # noqa: E402
from channels.TestSender import TestSender  # noqa: E402
from channels.VoiceInbound import VoiceInbound  # noqa: E402
from channels.VoiceSender import VoiceSender  # noqa: E402
from channels.WeixinSender import WeixinSender  # noqa: E402
from voice.voiceGateway import VoiceGateway  # noqa: E402
from voice.primaryAgentClient import PrimaryAgentClient  # noqa: E402
from voice.voicePipeline import VoicePipeline  # noqa: E402
from kernel.registry.ServiceCatalog import ServiceCatalog  # noqa: E402
from kernel.transport.HttpJson import split_url  # noqa: E402
from channels.InitiativeExecutor import InitiativeExecutor  # noqa: E402
from proactive.ProactiveClient import ProactiveClient  # noqa: E402
from voice.wakeWordDetector import WakeWordDetector  # noqa: E402

def main():
    """无参数；按配置装配发送器与入站适配器后常驻。"""
    catalog = ServiceCatalog(voice_path=ROOT / "config" / "voiceConfig.json")
    endpoint = catalog.get_service("channels")
    required = ("voiceBaseURL", "weixinAdminURL")
    missing = [key for key in required if not endpoint.get(key)]
    if missing:
        raise ValueError("Channels 服务目录缺少端点：" + ", ".join(missing))
    audio_router = endpoint["voiceBaseURL"]
    weixin_admin = endpoint["weixinAdminURL"]
    receiver = NotificationPuller(ROOT)
    senders = {
        "qq": QqSender(root=ROOT,
                       wakeup=receiver.notify),
        "voice": VoiceSender(audio_router, root=ROOT),
        "weixin": WeixinSender(weixin_admin, root=ROOT),
        "test": TestSender(str(ROOT)),
    }
    proactive = ProactiveClient(ROOT)
    pipeline = VoicePipeline(registry=catalog, agent=PrimaryAgentClient(root=ROOT))
    voice_cfg = getattr(catalog, "voice", {}) or {}
    pipeline.detector = WakeWordDetector(voice_cfg.get("wakeWords"), voice_cfg.get("wakeWordAliases"))
    active = threading.Event()
    # 监听决策在主动服务，事实只由Facts持有；通道仅提交请求与执行投递。
    service = GatewayService(ROOT, host=endpoint["host"], port=endpoint["port"],
                             senders=senders, agent=AgentBridge(root=ROOT), notification_config=endpoint)
    initiative = InitiativeExecutor(ROOT, pipeline, service.gateway.relay, proactive=proactive)
    voice_endpoint = split_url(audio_router)
    if (voice_endpoint.scheme != "http" or voice_endpoint.hostname not in ("127.0.0.1", "localhost")
            or voice_endpoint.port is None):
        raise ValueError("Channels voiceBaseURL 必须显式登记本机回环端口")
    voice = VoiceGateway(host=voice_endpoint.hostname, port=voice_endpoint.port,
                         pipeline=pipeline, activity=active, initiative=initiative,
                         proactive=proactive)
    voice_thread = threading.Thread(target=voice.serve_forever, daemon=True,
                                    name="SynLoveVoiceInMessageService")
    voice_thread.start()
    service.gateway.voice_inbound = VoiceInbound(audio_router, root=ROOT)
    service.initiative = initiative
    service.activity = active
    print("message gateway on %s:%d" % (service.host, service.port), flush=True)
    closed = threading.Event()
    service.notification_puller = receiver
    threading.Thread(target=receiver.run_background, args=(closed,), daemon=True,
                     name="SynLoveBackendNotifications").start()
    try:
        service.serve_forever()
    finally:
        closed.set()
        receiver.notify()
        voice.stop()
        voice_thread.join(timeout=5)


if __name__ == "__main__":
    main()
