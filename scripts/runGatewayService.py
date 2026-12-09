"""启动三通道消息网关微服务。参数：无。由计划任务 SynLove-MessageGateway 调用。"""

import json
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
sys.path.insert(0, str(ROOT.parent / "terminal-pc"))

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

CHANNEL_DEFAULTS = ServiceCatalog.DEFAULTS["channels"]


def load(name):
    """name为配置文件名；返回字典，缺失返回空。"""
    path = ROOT / "config" / name
    if not path.is_file():
        return {}
    return json.loads(path.read_text("utf-8-sig"))


def main():
    """无参数；按配置装配发送器与入站适配器后常驻。"""
    config = load("channels.json")
    catalog = ServiceCatalog(voice_path=ROOT / "config" / "voiceConfig.json")
    endpoint = catalog.get_service("channels")
    terminal = load("terminalConnection.json")
    audio_router = endpoint.get("voiceBaseURL", CHANNEL_DEFAULTS["voiceBaseURL"])
    weixin_admin = endpoint.get("weixinAdminURL", CHANNEL_DEFAULTS["weixinAdminURL"])
    senders = {
        "qq": QqSender(terminal.get("adminURL") or
                       endpoint.get("terminalAdminURL", CHANNEL_DEFAULTS["terminalAdminURL"]),
                       terminal.get("adminToken", ""),
                       endpoint.get("qqAdminURL", CHANNEL_DEFAULTS["qqAdminURL"]),
                       ROOT / "config" / "secrets.json", root=ROOT),
        "voice": VoiceSender(audio_router, root=ROOT),
        "weixin": WeixinSender(weixin_admin, root=ROOT),
        "test": TestSender(str(ROOT)),
    }
    proactive = ProactiveClient(ROOT)
    pipeline = VoicePipeline(registry=catalog, agent=PrimaryAgentClient(root=ROOT))
    active = threading.Event()
    # 监听决策在主动服务，事实只由Facts持有；通道仅提交请求与执行投递。
    service = GatewayService(ROOT, host=endpoint["host"], port=endpoint["port"],
                             senders=senders, agent=AgentBridge(root=ROOT), notification_config=endpoint)
    initiative = InitiativeExecutor(ROOT, pipeline, service.gateway.relay, proactive=proactive)
    voice_endpoint = split_url(audio_router)
    voice = VoiceGateway(host=voice_endpoint.hostname or endpoint["host"], port=voice_endpoint.port,
                         pipeline=pipeline, activity=active, initiative=initiative,
                         proactive=proactive)
    threading.Thread(target=voice.serve_forever, daemon=True,
                     name="SynLoveVoiceInMessageService").start()
    service.gateway.voice_inbound = VoiceInbound(audio_router, root=ROOT)
    service.initiative = initiative
    service.activity = active
    print("message gateway on %s:%d" % (service.host, service.port), flush=True)
    closed = threading.Event()
    receiver = NotificationPuller(ROOT)
    threading.Thread(target=receiver.run_background, args=(closed,), daemon=True,
                     name="SynLoveBackendNotifications").start()
    try:
        service.serve_forever()
    finally:
        closed.set()


if __name__ == "__main__":
    main()
