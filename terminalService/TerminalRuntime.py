"""功能：在独立终端服务进程内托管设备管理、本机执行和 VPS 传输入口。

注册参数root为主项目目录；从config/terminalConnection.json定位共享终端库与私有配置。
未配置时不启动；管理端口从 ServiceCatalog 读取，服务器本机设备直接执行已登记命令。
"""
import json
import socket
import threading
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from terminalService.TerminalServerConfig import TerminalServerConfig
from pathlib import Path


class TerminalRuntime:
    """让设备管理与服务器本机能力随终端服务启动、停止和诊断。"""

    def __init__(self, root):
        """root为主项目绝对目录；网络端点和身份仍由原有私有JSON配置提供。"""
        self.root = Path(root)
        self.stopped = threading.Event()
        self.http = self.node = self.local = self.manager = self.outbound = None
        self.thread = None
        self.http_thread = self.node_thread = None

    def start_runtime(self):
        """无参数；在当前终端服务进程创建管理与中继线程。"""
        bridge = self.root / "config/terminalConnection.json"
        if not bridge.is_file():
            return False
        from terminalService.fleetService.TerminalManager import TerminalManager
        from terminalService.fleetService.TerminalAdminHandler import TerminalAdminHandler
        from terminalService.RelayServerNode import RelayServerNode
        from terminalService.ServerLocalDevice import ServerLocalDevice
        server = TerminalServerConfig(self.root).read()
        from kernel.registry.ServiceCatalog import ServiceCatalog
        registry = ServiceCatalog(root=self.root)
        server["voiceGatewayURL"] = registry.get_service("channels")["voiceBaseURL"]
        port = registry.get_service("terminal")["port"]
        if int(server.get("adminPort", port)) != port:
            raise ValueError("终端管理端口与 ServiceCatalog 不一致")
        self.http = BoundedHttpServer(("127.0.0.1", port), TerminalAdminHandler,
                                        bind_and_activate=False)
        self.http.allow_reuse_address = False
        self.http.daemon_threads = False
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.http.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.http.server_bind()
            self.http.server_activate()
        except BaseException:
            self.http.server_close()
            self.http = None
            raise
        try:
            from terminalService.TerminalArtifactHandler import TerminalArtifactHandler
            from kernel.transport.NotificationPublisher import NotificationPublisher
            from facts.FactsClient import FactsClient
            self.manager = TerminalManager(server, notification_publisher=NotificationPublisher(self.root).push,
                                           device_facts=FactsClient(root=self.root).devices)
            host = self.host_config(server)
            self.http.artifacts = TerminalArtifactHandler(self.root, host["codingRoot"])
            self.local = ServerLocalDevice(self.manager, host)
            self.manager.local_device = self.local
            self.node = RelayServerNode(self.manager, server)
            self.http.manager, self.http.node, self.http.token = self.manager, self.node, server["adminToken"]
            self.http.owner = "terminalService"
            self.http.stop_event = self.stopped
            entry = server.get("outboundNodeEntry")
            config = server.get("outboundNodeConfig")
            if bool(entry) != bool(config):
                raise ValueError("业务出站节点入口与配置须同时登记")
            if entry:
                from kernel.process.ManagedRelayNode import ManagedRelayNode
                self.outbound = ManagedRelayNode(self.root, entry, config,
                                                 "business-outbound-node", {"webCollection", "video", "plugins"},
                                                 env_overrides={"SYNLOVE_SERVICE_CONFIG": str(registry.path)},
                                                 modes={"webCollection": {"synlove-plugin"},
                                                        "video": {"synlove-plugin"},
                                                        "plugins": {"synlove-plugin"}})
                self.outbound.start()
            self.http.outbound = self.outbound
            self.local.start_device()
            self.http_thread = threading.Thread(target=self.http.serve_forever, daemon=True)
            self.node_thread = threading.Thread(target=self.node.run_forever, daemon=True)
            self.http_thread.start()
            self.node_thread.start()
            self.thread = threading.Thread(target=self.maintain_runtime, daemon=True)
            self.thread.start()
            return True
        except BaseException:
            self.close_runtime()
            self.http = self.node = self.local = self.manager = self.outbound = None
            raise

    def host_config(self, server):
        """server 为终端服务私有配置；构造本机设备权限并禁止重复监听客户端端口。"""
        host = dict(server)
        host["deviceId"] = str(server.get("hostDeviceId") or "server")
        host["shellEnabled"] = bool(server.get("hostShellEnabled", True))
        host["codingRoot"] = str((self.root / "runtime/maintenanceExecutor").resolve())
        host.pop("token", None)
        host.pop("port", None)
        host.pop("outboundNodeEntry", None)
        host.pop("outboundNodeConfig", None)
        return host

    def maintain_runtime(self):
        """无参数；维护本机登记与完成通知，异常只记录类型，不落文件正文或凭据。"""
        state = self.root / "runtime/remoteControl/hostStatus.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        while not self.stopped.is_set():
            try:
                self.local.maintain_device()
                self.manager.deliver_notifications()
                outbound = self.outbound.maintain() if self.outbound else None
                value = {"ok": True, "owner": "terminal", "relayConnected": self.node.connected,
                         "outboundNodeRunning": outbound["running"] if outbound else None}
            except Exception as exc:
                value = {"ok": False, "owner": "terminal", "error": type(exc).__name__}
            temp = state.with_suffix(".tmp")
            temp.write_text(json.dumps(value), encoding="utf-8")
            temp.replace(state)
            self.stopped.wait(3)

    def close_runtime(self):
        """无参数；先停止接单并等待HTTP和宿主在途工作，再关闭本机执行与仓储，不影响其他应用。"""
        self.stopped.set()
        if self.node:
            self.node.stopped.set()
        if self.outbound:
            self.outbound.close()
        if self.http:
            if self.http_thread and self.http_thread.is_alive():
                self.http.shutdown()
            self.http.server_close()
        for worker in (self.http_thread, self.node_thread, self.thread):
            if worker is not None and worker.is_alive() and threading.current_thread() is not worker:
                worker.join()
        if self.local:
            self.local.close_device()
        if self.manager:
            self.manager.close()
        self.http = self.node = self.local = self.manager = self.outbound = None
        self.http_thread = self.node_thread = self.thread = None
