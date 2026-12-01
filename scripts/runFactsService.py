"""启动事实层微服务。参数：无。由计划任务 SynLove-FactsService 调用。"""

import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from services.LogBus import bind, capture_stdio, install_excepthook  # noqa: E402
LOG = bind("facts", ROOT)
capture_stdio("facts", ROOT)
install_excepthook(LOG)
LOG.info("服务启动 runFactsService.py")
sys.path.insert(0, str(ROOT.parent / "terminal-pc"))
sys.path.insert(0, str(ROOT.parent / "backend-service"))

from facts.FactsService import FactsService  # noqa: E402
from facts.DeviceFactStore import DeviceFactStore  # noqa: E402
from facts.PresenceRuntime import PresenceRuntime  # noqa: E402
from facts.ServiceWatchdog import ServiceWatchdog  # noqa: E402
from facts.ActivationRuntime import ActivationRuntime  # noqa: E402
from facts.qq.QqChannelFact import QqChannelFact  # noqa: E402
from facts.weixin.WeixinChannelFact import WeixinChannelFact  # noqa: E402
from terminalConnection.client.TerminalApiClient import TerminalApiClient  # noqa: E402


def main():
    """无参数；读取 config/facts.json（可选）后常驻运行。"""
    import json
    config_path = ROOT / "config" / "facts.json"
    config = {}
    if config_path.is_file():
        config = json.loads(config_path.read_text("utf-8-sig"))
    reasoning_path = ROOT / "config" / "presenceReasoning.json"
    reasoning = (json.loads(reasoning_path.read_text("utf-8-sig"))
                 if reasoning_path.is_file() else {})
    runtime = PresenceRuntime(ROOT, config=reasoning).start()
    watchdog = ServiceWatchdog(ROOT).start()
    activation = ActivationRuntime(ROOT).start()
    terminal = None
    terminal_config = ROOT / "config" / "terminalConnection.json"
    if terminal_config.is_file():
        terminal = TerminalApiClient(terminal_config)

    def read_devices():
        """无参数；通过终端管理 HTTP 读取设备状态，供 Facts 对外发布。"""
        if terminal is None:
            raise RuntimeError("终端管理未配置")
        return terminal.request_json("GET", "/v1/devices")

    device_store = DeviceFactStore(ROOT / "runtime" / "facts" / "devices.sqlite")
    channel_facts = {"qq": QqChannelFact(ROOT), "weixin": WeixinChannelFact(ROOT)}
    service = FactsService(ROOT, host=config.get("host", "127.0.0.1"),
                           port=int(config.get("port", 8802)), devices=read_devices,
                           device_store=device_store, channel_facts=channel_facts)
    def refresh_loop():
        """无参数；周期采集终端状态，失败时保留 Facts 最近快照。"""
        while True:
            try:
                service.refresh_devices()
            except Exception as error:
                LOG.warning("终端事实刷新失败：%s", type(error).__name__)
            time.sleep(5)
    threading.Thread(target=refresh_loop, daemon=True, name="SynLoveFactsDeviceRefresh").start()
    service.watchdog = watchdog
    service.activation = activation
    print("facts service on %s:%d" % (service.host, service.port), flush=True)
    service.serve_forever()


if __name__ == "__main__":
    main()
