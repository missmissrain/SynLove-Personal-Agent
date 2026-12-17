"""功能：插件服务唯一 HTTP 监听与装配。
实现：公共 MCP 层注册插件；HTTP 处理器单独分文件。
注册参数：root为项目根；默认地址读取ServiceCatalog的plugins，host/port可显式覆盖，仅允许回环监听。
"""
from functools import partial
import argparse
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from pathlib import Path
import threading
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.security.ServiceCredential import ServiceCredential
from pluginService.service.PluginHttpHandler import PluginHttpHandler
from pluginService.service.PluginServiceApp import PluginServiceApp
from kernel.storage.ArtifactStore import ArtifactStore
from pluginService.service.mcp.PluginMcp import PluginMcp
from pluginService.service.PluginScheduleService import PluginScheduleService
from pluginService.service.PluginDataConfig import PluginDataConfig
from pluginService.service.CodingTaskService import CodingTaskService


class PluginService:
    """公共服务壳，插件不得自行创建另一套协议入口。"""

    def __init__(self, root, host=None, port=None):
        """root 为项目根；host/port 可覆盖监听配置，0 为随机端口。"""
        if host is not None and host not in ("127.0.0.1", "localhost"):
            raise ValueError("插件 MCP 当前仅开放本机；远程接入须先配置统一鉴权")
        registry = None
        declared = {}
        try:
            registry = ServiceCatalog(root=root)
            cfg = registry.get_service("plugins")
            declared = registry.data["services"].get("plugins", {})
        except FileNotFoundError:
            if port is None:
                raise
            cfg = {}
        self.token = ServiceCredential.resolve_key(cfg)
        # 服务目录为所有服务提供默认环境变量名，只有显式登记才要求必须提供凭据。
        if (declared.get("apiKeyEnv") or declared.get("apiKeyRef")) and not self.token:
            raise ValueError("插件服务已配置鉴权，但缺少访问凭据")
        self.files = ArtifactStore(Path(root) / "runtime" / "pluginService" / "files")
        if registry is not None:
            binding = PluginDataConfig(root, registry)
            roots = binding.roots
            configs = {name: binding.config_for(name) for name in binding.configs}
            configs["video"]["artifactStore"] = self.files
        else:
            roots = {}
            configs = {"video": {"artifactStore": self.files}}
        self.app = PluginServiceApp(Path(root) / "pluginService", data_roots=roots, data_configs=configs)
        self.coding_tasks = CodingTaskService(root, self.app, self.files)
        self.app.data_configs.setdefault("coding", {})["taskService"] = self.coding_tasks
        if cfg.get("management") == "disabled":
            raise RuntimeError("插件服务已禁用")
        # 随机端口实例是隔离测试/临时探针，不应扫描宿主机全局计划任务。
        # 生产托管实例仍必须执行旧调度迁移检查，避免第二套调度并行运行。
        if registry is not None and cfg.get("management") == "managed" and port != 0:
            from microServices.LegacyServiceMigration import LegacyServiceMigration
            LegacyServiceMigration(root, registry=registry).check()
        self.host = host or cfg.get("host", "127.0.0.1")
        if self.host not in ("127.0.0.1", "localhost"):
            raise ValueError("插件 MCP 当前仅开放本机；远程接入须先配置统一鉴权")
        self.port = int(cfg["port"] if port is None else port)
        self.mcp = PluginMcp(self.app)
        self.schedule = PluginScheduleService(root, self.app)
        self.server = None

    def admin_memory(self, body):
        """body 为记忆管理请求；经唯一插件入口交给记忆插件持久执行。"""
        return self.app.invoke("memory", "admin_request", body)["structuredContent"]

    def serve_forever(self):
        """无参数；阻塞监听，处理器只委托同一公共层。"""
        server = BoundedHttpServer(
            (self.host, self.port), partial(PluginHttpHandler, service=self))
        server.daemon_threads = True
        self.server = server
        try:
            server.serve_forever()
        finally:
            try:
                self.schedule.close()
            finally:
                try:
                    self.app.close()
                finally:
                    server.server_close()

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
