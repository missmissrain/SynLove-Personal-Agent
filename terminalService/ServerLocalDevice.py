"""功能：在服务器主项目的管理进程内执行本机命令、文件操作与完成通知，不启动终端客户端。

注册参数manager为现有终端管理器，config为本机权限及回环配置；默认设备ID为server。
保留原设备登记及本地通知接口，不使用自连心跳或VPS回环搬运本机文件。
"""
import os
import platform
import queue
import threading
import uuid
from http.server import HTTPServer
from pathlib import Path
from terminalConnection.client.CommandExecutor import CommandExecutor
from terminalConnection.client.TerminalJournal import TerminalJournal
from terminalConnection.client.TerminalLocalHandler import TerminalLocalHandler
from terminalConnection.completion.CompletionWatcher import CompletionWatcher
from terminalConnection.music.MusicPlayer import MusicPlayer


class ServerLocalDevice:
    """复用服务器数据库与执行器，在宿主生命周期中提供服务器本机能力。"""

    def __init__(self, manager, config):
        """manager/config提供业务库与本机授权；端口绑定失败终止接管，不抢其他进程。"""
        self.manager, self.config = manager, config
        self.ident = config.get("deviceId", "server")
        self.boot = uuid.uuid4().hex
        self.root = Path(config["runtimeDir"])
        self.root.mkdir(parents=True, exist_ok=True)
        self.commands = queue.Queue(maxsize=32)
        self.stopped = threading.Event()
        try:
            self.player = MusicPlayer(config)
        except ValueError:
            self.player = None
        self.executor = CommandExecutor(self.player, config.get("shellEnabled", False),
            self.root, config.get("screenObservationEnabled", False), coding_root=config.get("codingRoot"))
        self.http = None
        if config.get("token"):
            self.http = HTTPServer(("127.0.0.1", int(config.get("port", 17863))), TerminalLocalHandler)
            self.http.player, self.http.token = self.player, config["token"]
            self.http.agent, self.http.max_body = self, 65536
        self.journal = TerminalJournal(self.root / "terminal.sqlite")
        self.watcher = CompletionWatcher(self.journal)
        manager.store.get_device(self.ident)
        manager.store.recover_local_commands(self.ident)
        self.refresh_device()

    def refresh_device(self):
        """无参数；从真实本机依赖刷新能力，记录宿主在线状态，不发送网络心跳。"""
        caps = ["device.probe"] + self.watcher.available_capabilities()
        if self.config.get("shellEnabled"):
            caps += ["shell.exec", "software.locate", "coding.run", "coding.opencode", "file.transfer"]
            if os.name == "nt":
                caps += ["screen.capture"]
        if self.executor.audio:
            caps += ["audio.playback"]
        if self.executor.observer.enabled and os.name == "nt":
            caps += ["screen.observe"]
        if self.player:
            caps += ["music.play"]
        self.manager.store.refresh_local_device(self.ident, self.boot, platform.system(), caps)

    def start_device(self):
        """无参数；在宿主内启动有界串行执行线程和原有本地通知监听。"""
        if self.http:
            threading.Thread(target=self.http.serve_forever, daemon=True).start()
        threading.Thread(target=self.execute_commands, daemon=True).start()

    def enqueue_command(self, key):
        """key为服务器已经登记的请求；只加入一次性本机执行队列，不调用网络。"""
        self.commands.put_nowait(key)

    def execute_commands(self):
        """无参数；原子抢占服务器命令，正文来自内存，未知操作不自动重放。"""
        store = self.manager.store
        while not self.stopped.is_set():
            try:
                key = self.commands.get(timeout=1)
            except queue.Empty:
                continue
            try:
                command = store.local_command(key, self.boot)
                if command is None:
                    continue
                if command.get("private"):
                    value = {"ok":False,"unknown":True,"error":"命令正文已释放"}
                else:
                    value = self.executor.run_command(command)
                store.complete_local_command(key, command, value)
            except Exception as exc:
                store.fail_local_command(key, type(exc).__name__)
            finally:
                self.commands.task_done()

    def maintain_device(self):
        """无参数；刷新本机状态并把编码完成事件直接交给主项目通知队列。"""
        self.refresh_device()
        settings = self.manager.store.device_settings(self.ident)
        self.watcher.scan_sources(settings)
        events, _ = self.journal.pending_items()
        for event in events:
            self.manager.store.enqueue_message(self.ident + ":" + event["id"], self.ident, event)
        self.journal.acknowledge_items([item["id"] for item in events], [])

    def close_device(self):
        """无参数；停止本机入口并如实清除在线租约，不结束正在使用的应用。"""
        self.stopped.set()
        if self.http:
            self.http.shutdown()
            self.http.server_close()
        self.manager.store.release_local_device(self.ident, self.boot)
