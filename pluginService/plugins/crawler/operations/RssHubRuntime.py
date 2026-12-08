"""功能：归并 RSSHub 启动及巡检。实现：解析既有构建路径，用服务锁和进程管理器启动。
注册参数：root 为项目根；manager 可注入进程管理器；默认检查回环端口。
"""

import os
import shutil
import socket
import time
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.process.ServiceLease import ServiceLease
from kernel.transport.HttpJson import JsonHttpClient


class RssHubRuntime:
    """为插件抓取提供唯一的 RSSHub 受管运行入口。"""

    def __init__(self, root, manager=None):
        """root 为项目根；manager 供启动和停止受管进程。"""
        self.root, self.manager = Path(root).resolve(), manager

    def directory(self):
        """无参数；定位现有上游检出，默认沿用原安装器目录。"""
        folders = (self.root / "plugins/crawl/rsshub/RSSHub", self.root / "rsshub/RSSHub")
        return next((folder for folder in folders if (folder / "dist/index.mjs").is_file()),
                    next((folder for folder in folders if (folder / "package.json").is_file()), folders[0]))

    def ensure(self, config, env):
        """config 为 RSSHub 服务登记；env 为运行环境；返回可记录的启动状态。"""
        if config["management"] != "managed":
            return config["management"]
        port = config["port"]
        runtime = self.root / "runtime"
        lease = ServiceLease(runtime / "rsshub-start.lock")
        try:
            lease.acquire()
        except RuntimeError:
            return "starting"
        try:
            if self._port_open(port):
                return "already_running" if self._healthy(port) else "port_unhealthy"
            folder = self.directory()
            entry = folder / "dist/index.mjs"
            if not entry.is_file():
                return "missing_build"
            node = env.get("DSH_NODE") or shutil.which("node") or "node"
            child_env = {**env, "HOST": "127.0.0.1", "PORT": str(port), "NODE_ENV": "production",
                         "NODE_OPTIONS": "--max-http-header-size=32768"}
            self.manager = self.manager or ProcessManager(self.root)
            child = self.manager.spawn(ProcessSpec("rsshub", [node, str(entry)], cwd=folder, env=child_env,
                                                   log_path=runtime / "rsshub.log"))
            for _ in range(40):
                if child.poll() is not None:
                    return "start_failed"
                if self._healthy(port):
                    (runtime / "rsshub.pid").write_text(str(child.pid), encoding="utf-8")
                    return "started"
                time.sleep(0.5)
            self.manager.stop("rsshub", tree=True)
            return "start_failed"
        finally:
            lease.close()

    @staticmethod
    def _healthy(port):
        """port 为回环端口，查询 RSSHub 的 HTTP 健康路径。"""
        try:
            client = JsonHttpClient(f"http://127.0.0.1:{port}", timeout=0.5)
            status, _ = client.request_response("GET", "/healthz", accept_errors=True)
            return status == 200
        except (OSError, ValueError):
            return False

    @staticmethod
    def _port_open(port):
        """port 为配置的回环端口；返回是否可建立 TCP 连接。"""
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            return False
