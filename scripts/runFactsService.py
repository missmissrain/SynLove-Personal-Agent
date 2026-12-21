"""启动事实层微服务。

功能：只装配事实服务及终端协议客户端；不导入后台业务实现。
注册参数：无；计划任务 SynLove-FactsService 调用。
"""

import os
import sys
import threading
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from services.LogBus import bind, capture_stdio, install_excepthook  # noqa: E402
LOG = bind("facts", ROOT)
capture_stdio("facts", ROOT)
install_excepthook(LOG)
LOG.info("服务启动 runFactsService.py")

from tools.ProcessProbe import ProcessProbe  # noqa: E402
from facts.ChannelConnections import ChannelConnections  # noqa: E402
from facts.weixin.StateRepository import StateRepository  # noqa: E402
from facts.FactsService import FactsService  # noqa: E402
from kernel.registry.ServiceCatalog import ServiceCatalog  # noqa: E402
from facts.DeviceFactStore import DeviceFactStore  # noqa: E402
from facts.observation.ObservationRepository import ObservationRepository
from facts.observation.ObservationRuntime import ObservationRuntime  # noqa: E402
from facts.ServiceWatchdog import ServiceWatchdog  # noqa: E402
from facts.StackGuardian import StackGuardian  # noqa: E402
from facts.qq.QqChannelFact import QqChannelFact  # noqa: E402
from facts.qq.QqGatewayRepository import QqGatewayRepository  # noqa: E402
from facts.qq.QqRepository import QqRepository
from facts.weixin.WeixinChannelFact import WeixinChannelFact  # noqa: E402
from kernel.registry.RuntimePaths import RuntimePaths
from kernel.terminal.TerminalApiClient import TerminalApiClient  # noqa: E402


def main():
    """无参数；只按统一服务目录装配监听地址，不读取第二份facts.json登记。"""
    catalog = ServiceCatalog(root=ROOT)
    config = catalog.get_service('facts')
    settings = catalog.observation_settings()
    key, events = settings["key"], settings["path"]
    guardian = StackGuardian(ROOT, catalog=catalog).start()
    watchdog = ServiceWatchdog(ROOT, catalog=catalog, guardian=guardian).start()
    terminal = None
    terminal_config = ROOT / "config" / "terminalConnection.json"
    if terminal_config.is_file():
        terminal = TerminalApiClient(terminal_config)

    def read_devices():
        """无参数；通过终端管理 HTTP 读取设备状态，供 Facts 对外发布。"""
        if terminal is None:
            raise RuntimeError("终端管理未配置")
        try:
            return terminal.request_json("GET", "/v1/device-observations")
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            value = terminal.request_json("GET", "/v1/devices")
            if isinstance(value, dict) and "offlineSeconds" not in value:
                value = {"offlineSeconds": 60, **value}
            return value

    device_store = DeviceFactStore(ROOT / "runtime" / "facts" / "devices.sqlite")
    local_path = RuntimePaths(ROOT).state
    state = StateRepository(catalog.weixin_database_path() or local_path)
    if state.database.path.resolve() == local_path.resolve():
        state.import_legacy_routes(Path(os.environ.get("DSH_WEIXIN_STATE_FILE")
                                        or ROOT / "runtime/weixin-route-state.json"))
    qq_path, import_legacy_qq = catalog.qq_storage()
    qq = QqRepository(qq_path)
    if import_legacy_qq:
        qq_home = RuntimePaths(ROOT).home
        legacy_lease = QqGatewayRepository(qq_home / "qq-gateway-lease.db")
        qq.import_legacy_outbox(Path(os.environ.get("DSH_QQ_OUTBOX") or qq_home / "qq-outbox.json"),
                                legacy_lease.get, lambda pid: ProcessProbe.process_alive(pid, strict=True))
    channel_facts = {"qq": QqChannelFact(ROOT, qq),
                     "weixin": WeixinChannelFact(state)}
    def read_lease():
        """读取本宿主的租约事实，缺少旧状态库时允许控制台显示未知。"""
        if state.database.path.is_file():
            return state.diagnostics().get("lease") or {}

    channel_facts["connections"] = ChannelConnections(
        ROOT, read_lease, lambda pid: ProcessProbe.process_alive(pid, strict=True),
        repository=state, qq_lease=channel_facts["qq"].read_lease,
    )
    observation = ObservationRuntime(ROOT, events=events)
    try:
        observation.start()
    except OSError as error:
        LOG.warning("观测工作进程启动失败：%s", type(error).__name__)
    service = FactsService(ROOT, host=config['host'],
                           port=config['port'], devices=read_devices,
                           device_store=device_store, channel_facts=channel_facts, observation=observation,
                           observation_writer=ObservationRepository(events) if key else None, observation_key=key)
    stop = threading.Event()

    def refresh_loop():
        """无参数；周期采集终端状态，失败时保留 Facts 最近快照。"""
        while not stop.is_set():
            try:
                observation.start()
            except (OSError, RuntimeError) as error:
                if not stop.is_set():
                    LOG.warning("观测工作进程启动失败：%s", type(error).__name__)
            try:
                service.refresh_devices()
            except Exception as error:
                LOG.warning("终端事实刷新失败：%s", type(error).__name__)
            stop.wait(5)
    threading.Thread(target=refresh_loop, daemon=True, name="SynLoveFactsDeviceRefresh").start()
    service.watchdog = watchdog
    service.stack_guardian = guardian
    print("facts service on %s:%d" % (service.host, service.port), flush=True)
    try:
        service.serve_forever()
    finally:
        stop.set()
        service.stack_guardian.stop()
        observation.close()


if __name__ == "__main__":
    main()
