"""功能：在独立终端服务进程内托管设备管理、本机执行和VPS传输入口。

注册参数root为主项目目录；从config/terminalConnection.json定位共享终端库与私有配置。
未配置时不启动；管理端口从 ServiceCatalog 读取，服务器本机设备直接执行已登记命令。
"""
import json
import os
import socket
import sys
import threading
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from terminalService.TerminalRepo import TerminalRepo
from terminalService.TerminalServerConfig import TerminalServerConfig
from pathlib import Path


class TerminalRuntime:
    """让设备管理与服务器本机能力随终端服务启动、停止和诊断。"""

    def __init__(self, root):
        """root为主项目绝对目录；网络端点和身份仍由原有私有JSON配置提供。"""
        self.root = Path(root)
        self.stopped = threading.Event()
        self.http = self.node = self.local = self.manager = None
        self.thread = None

    def start_runtime(self):
        """无参数；在当前终端服务进程创建管理与中继线程。"""
        bridge = self.root / "config/terminalConnection.json"
        if not bridge.is_file():
            return False
        repo = TerminalRepo(self.root).ensure_importable()
        from terminalService.fleetService.TerminalManager import TerminalManager
        from terminalService.fleetService.TerminalAdminHandler import TerminalAdminHandler
        from terminalService.RelayServerNode import RelayServerNode
        from terminalService.ServerLocalDevice import ServerLocalDevice
        server = TerminalServerConfig(self.root).read()
        local_path = repo / "config/TerminalConfig.json"
        local = self.normalize_config(json.loads(local_path.read_text(encoding="utf-8-sig")), repo) \
            if local_path.is_file() else {}
        from kernel.registry.ServiceCatalog import ServiceCatalog
        registry = ServiceCatalog(root=self.root)
        server["voiceGatewayURL"] = registry.get_service("channels")["voiceBaseURL"]
        port = registry.get_service("terminal")["port"]
        if int(server.get("adminPort", port)) != port:
            raise ValueError("终端管理端口与 ServiceCatalog 不一致")
        self.http = BoundedHttpServer(("127.0.0.1", port), TerminalAdminHandler,
                                        bind_and_activate=False)
        self.http.allow_reuse_address = False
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
            self.manager = TerminalManager(server, notification_publisher=NotificationPublisher(self.root).push)
            host = self.host_config(server, local)
            self.http.artifacts = TerminalArtifactHandler(self.root, host["codingRoot"])
            self.local = ServerLocalDevice(self.manager, host)
            self.manager.local_device = self.local
            self.node = RelayServerNode(self.manager, server)
            self.http.manager, self.http.node, self.http.token = self.manager, self.node, server["adminToken"]
            self.http.owner = "terminalService"
            self.http.stop_event = self.stopped
            self.local.start_device()
            threading.Thread(target=self.http.serve_forever, daemon=True).start()
            threading.Thread(target=self.node.run_forever, daemon=True).start()
            self.thread = threading.Thread(target=self.maintain_runtime, daemon=True)
            self.thread.start()
            return True
        except BaseException:
            self.stopped.set()
            if self.node:
                self.node.stopped.set()
            if self.local:
                self.local.close_device()
            if self.manager:
                self.manager.close()
            self.http.server_close()
            self.http = self.node = self.local = self.manager = None
            raise

    def normalize_config(self, config, repo):
        """config 为终端私有配置，repo 为终端仓库根；按旧启动协议解析相对路径。"""
        value = dict(config)
        for name in ("runtimeDir", "keyPath", "tlsCaFile", "ffplay"):
            path = value.get(name)
            if isinstance(path, str) and path and not os.path.isabs(path):
                value[name] = str((repo / path).resolve())
        return value

    def host_config(self, server, local):
        """server 为管理器私有配置，local 为可选设备侧配置；构造本机设备权限并禁止重复监听客户端端口。"""
        host = dict(server)
        for name in ("ffplay", "volume"):
            if name in local:
                host[name] = local[name]
        host["deviceId"] = str(server.get("hostDeviceId") or "server")
        host["shellEnabled"] = bool(server.get("hostShellEnabled", True))
        host["codingRoot"] = str((self.root / "runtime/maintenanceExecutor").resolve())
        host.pop("token", None)
        host.pop("port", None)
        return host

    def maintain_runtime(self):
        """无参数；维护本机登记与完成通知，异常只记录类型，不落文件正文或凭据。"""
        state = self.root / "runtime/remoteControl/hostStatus.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        while not self.stopped.is_set():
            try:
                self.local.maintain_device()
                self.manager.deliver_notifications()
                value = {"ok": True, "owner": "terminal", "relayConnected": self.node.connected}
            except Exception as exc:
                value = {"ok": False, "owner": "terminal", "error": type(exc).__name__}
            temp = state.with_suffix(".tmp")
            temp.write_text(json.dumps(value), encoding="utf-8")
            temp.replace(state)
            self.stopped.wait(3)

    def close_runtime(self):
        """无参数；释放宿主线程和监听端口，不关闭用户正在使用的其他应用。"""
        self.stopped.set()
        if self.node:
            self.node.stopped.set()
        if self.local:
            self.local.close_device()
        if self.manager:
            self.manager.close()
        if self.http:
            self.http.shutdown()
            self.http.server_close()
        if self.thread:
            self.thread.join(timeout=5)
