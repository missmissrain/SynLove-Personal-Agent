"""功能：在服务器主项目的终端服务内执行本机命令、文件操作与完成通知。

实现：复用终端服务唯一管理入口与设备仓储，不启动独立本机 HTTP 监听。
注册参数：manager 为终端管理器，config 为本机权限配置；默认设备 ID 为 server。
"""
import os
import platform
import queue
import threading
import uuid
from pathlib import Path
from kernel.terminal.runtime.client.CommandExecutor import CommandExecutor
from kernel.terminal.runtime.client.TerminalJournal import TerminalJournal
from kernel.terminal.runtime.completion.CompletionWatcher import CompletionWatcher
from kernel.terminal.runtime.music.MusicPlayer import MusicPlayer


class ServerLocalDevice:
    """复用服务器数据库与执行器，在宿主生命周期中提供服务器本机能力。"""

    def __init__(self, manager, config):
        """manager/config提供业务库与本机授权；端口绑定失败终止接管，不抢其他进程。"""
        self.manager, self.config = manager, config
        self.ident = config.get("deviceId", "server")
        manager.store.register_local_identity(self.ident, manager.identity.public_key())
        self.boot = uuid.uuid4().hex
        self.root = Path(config["runtimeDir"])
        self.root.mkdir(parents=True, exist_ok=True)
        self.commands = queue.Queue(maxsize=32)
        self.stopped = threading.Event()
        self.worker = None
        try:
            self.player = MusicPlayer(config)
        except ValueError:
            self.player = None
        self.executor = CommandExecutor(self.player, config.get("shellEnabled", False),
            self.root, config.get("screenObservationEnabled", False), coding_root=config.get("codingRoot"))
        self.journal = TerminalJournal(self.root / "terminal.sqlite")
        self.watcher = CompletionWatcher(self.journal)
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
        """无参数；在终端服务内启动本机串行执行线程。"""
        if self.stopped.is_set():
            raise RuntimeError("本机终端已关闭，不能复用旧实例")
        if self.worker is not None and self.worker.is_alive():
            return
        self.worker = threading.Thread(target=self.execute_commands, daemon=True)
        self.worker.start()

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
        if self.worker is not None and threading.current_thread() is not self.worker:
            self.worker.join()
        self.manager.store.release_local_device(self.ident, self.boot)
        self.journal.db.close()
