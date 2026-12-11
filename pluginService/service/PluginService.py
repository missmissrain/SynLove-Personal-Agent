"""功能：插件服务唯一 HTTP 监听与装配。
实现：公共 MCP 层注册插件；HTTP 处理器单独分文件，保留迁移期旧路由。
注册参数：root为项目根；默认地址读取ServiceCatalog的plugins，host/port可显式覆盖，仅允许回环监听。
"""
from functools import partial
import argparse
from http.server import ThreadingHTTPServer
from pathlib import Path
import threading
from kernel.registry.ServiceCatalog import ServiceCatalog
from services.ServiceCredential import ServiceCredential
from pluginService.service.PluginHttpHandler import PluginHttpHandler
from pluginService.service.PluginServiceApp import PluginServiceApp
from pluginService.plugins.memory.MemoryAdminService import MemoryAdminService
from pluginService.service.mcp.PluginMcp import PluginMcp


class PluginService:
    """公共服务壳，插件不得自行创建另一套协议入口。"""

    def __init__(self, root, host=None, port=None):
        """root 为项目根；host/port 可覆盖监听配置，0 为随机端口。"""
        if host is not None and host not in ("127.0.0.1", "localhost"):
            raise ValueError("插件 MCP 当前仅开放本机；远程接入须先配置统一鉴权")
        self.app = PluginServiceApp(Path(root) / "pluginService")
        try:
            cfg = ServiceCatalog(root=root).get_service("plugins")
        except FileNotFoundError:
            if port is None:
                raise
            cfg = {}
        if cfg.get("management") == "disabled":
            raise RuntimeError("插件服务已禁用")
        self.host = host or cfg.get("host", "127.0.0.1")
        if self.host not in ("127.0.0.1", "localhost"):
            raise ValueError("插件 MCP 当前仅开放本机；远程接入须先配置统一鉴权")
        self.port = int(cfg["port"] if port is None else port)
        self.token = ServiceCredential.resolve_key(cfg) if cfg.get("apiKeyEnv") else ""
        self.memory_admin = None
        self.memory_admin_lock = threading.Lock()
        self.mcp = PluginMcp(self.app)
        self.server = None

    def admin_memory(self, body):
        """body 为记忆管理请求；首次调用时才打开所属操作仓储，普通插件启动不写盘。"""
        with self.memory_admin_lock:
            if self.memory_admin is None:
                self.memory_admin = MemoryAdminService(self.app, self.app.root.parent)
        return self.memory_admin.call(body)

    def serve_forever(self):
        """无参数；阻塞监听，处理器只委托同一公共层。"""
        server = ThreadingHTTPServer(
            (self.host, self.port), partial(PluginHttpHandler, service=self))
        server.daemon_threads = True
        self.server = server
        server.serve_forever()

    @staticmethod
    def run():
        """无参数；读取显式根目录和监听参数，启动唯一插件服务进程。"""
        parser = argparse.ArgumentParser()
        parser.add_argument("--root", required=True, help="个人代理项目根目录")
        parser.add_argument("--host", default=None)
        parser.add_argument("--port", type=int, default=None)
        args = parser.parse_args()
        PluginService(args.root, args.host, args.port).serve_forever()

    def start(self):
        """无参数；后台启动并返回实例，生命周期由外层运行时管理。"""
        threading.Thread(target=self.serve_forever, daemon=True, name="SynLovePlugins").start()
        return self


if __name__ == "__main__":
    PluginService.run()
