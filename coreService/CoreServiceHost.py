"""Core 控制服务 HTTP 入口。参数 service/host/port/config；默认仅回环，非回环须独立 Bearer 密钥。"""

import argparse
import json
import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kernel.transport.HttpJson import split_url
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.process.ServiceLease import ServiceLease
from kernel.transport.ServiceTransport import ServiceTransport
from kernel.transport.BoundedHttpServer import BoundedHttpServer


class CoreServiceHost:
    """Core 配置、会话和任务只读接口的独立服务宿主。"""

    SERVICES = ("core",)

    def __init__(self, name, registry, root=ROOT, readiness=None):
        """name/registry 为 Core 与服务目录；root 为数据根，readiness 为探针。"""
        if name not in self.SERVICES:
            raise ValueError("未知业务服务")
        self.name, self.root, self.registry, self.cfg = name, Path(root), registry, registry.get_service(name)
        self.readiness = readiness
        self.state = (self.root / self.cfg["dataDir"] if self.cfg.get("dataDir")
                      else self.root / "runtime" / "microServices" / name).resolve()
        self.server = None
        self.key = os.environ.get(self.cfg.get("apiKeyEnv", ""), "")
        from coreService.CoreSettingsStore import CoreSettingsStore
        from coreService.CoreEnvSettings import CoreEnvSettings
        from coreService.CoreBackendPreference import CoreBackendPreference
        from coreService.CorePresetFile import CorePresetFile
        from coreService.CoreToolInventory import CoreToolInventory
        from coreService.CoreTerminalAdmin import CoreTerminalAdmin
        from coreService.PersonaStore import PersonaStore
        self.settings = CoreSettingsStore(self.root)
        self.env_settings = CoreEnvSettings(self.root)
        self.backend_preference = CoreBackendPreference(self.root)
        self.preset_file = CorePresetFile(self.root)
        self.tool_inventory = CoreToolInventory(self.root)
        self.terminal_admin = CoreTerminalAdmin(self.root)
        self.personas = PersonaStore(self.root)
        self.lease = ServiceLease(self.state / "service.lock").acquire()
    def health(self):
        """无参数；默认返回存活状态，注入所属依赖探针时返回真实就绪状态与数据迁移收据。"""
        value = {"ok": True, "service": self.name, "protocol": 1, "busy": False}
        if self.readiness is not None:
            value['ok'] = self.readiness.check_ready()
            path = self.root / 'runtime/migrationReceipt.json'
            receipt = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
            value['migrationId'] = receipt.get('migrationId')
        return value

    def query_tasks(self, query):
        """query 为已解析查询参数；Core 只读接口返回固定任务查询结果，不接受数据库路径或 SQL。"""
        from coreService.storage.TaskStoreRepository import TaskStoreRepository
        operation = query.get("operation", [""])[0]
        if operation not in ("active_count", "find_by_origin", "recent_requests", "updated_between", "progress_count"):
            raise ValueError("未知任务查询")
        path = self.root / "runtime" / "agentTasks" / "taskStore.sqlite"
        if not path.is_file():
            if operation in ("active_count", "progress_count"):
                return 0
            return None if operation == "find_by_origin" else []
        repo = TaskStoreRepository(path)
        if operation == "active_count":
            return repo.active_count()
        if operation == "find_by_origin":
            return repo.find_by_origin(query.get("delivery", [""])[0])
        if operation == "progress_count":
            return repo.progress_count(query.get("task_id", [""])[0])
        since = int(query.get("since", [0])[0])
        if operation == "recent_requests":
            return repo.recent_requests(since, int(query.get("limit", [400])[0]))
        return repo.updated_between(since, int(query.get("until", [0])[0]),
                                    int(query.get("limit", [1000])[0]))

    def query_session_transcript(self, query):
        """query 为毫秒窗口与正文上限；只从 Core 所属会话库返回脱敏素材。"""
        if self.name != "core":
            raise ValueError("只有 Core 可读取会话")
        from coreService.SessionTranscript import SessionTranscript, find_session_root
        since = int(query.get("since", [0])[0])
        until = int(query.get("until", [0])[0])
        max_chars = int(query.get("max_chars", [14000])[0])
        if since < 0 or until <= since or not 1 <= max_chars <= 14000:
            raise ValueError("会话窗口无效")
        home = Path(os.environ.get("DSH_HOME") or self.root / "runtime/dsh") / "sessions"
        source = find_session_root(home, self.root)
        return SessionTranscript(source).build(since, until, max_chars) if source else None

    def core_request(self, method, path, body=None):
        """method/path为GUI请求；只转发固定本机控制台API，禁止客户端选择上游地址。"""
        if self.name != "core" or not path.startswith("/api/") or "\r" in path or "\n" in path:
            raise ValueError("非法核心API")
        console_url = self.cfg.get("upstreamURL")
        if not console_url:
            raise ValueError("core.upstreamURL 未在 ServiceCatalog 登记")
        cfg = {**self.cfg, "baseURL": console_url, "apiKeyEnv": ""}
        upstream = split_url(cfg["baseURL"])
        if upstream.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("核心服务必须与其状态控制台同机部署")
        return ServiceTransport(cfg).request(method, path, body)

    def serve(self, host, port):
        """host/port为监听地址；非回环监听强制Bearer；主线程负责关闭执行池和锁。"""
        if host not in ("127.0.0.1", "localhost", "::1") and not self.key:
            self.close()
            raise ValueError("非回环监听必须设置服务apiKeyEnv对应密钥")

        from coreService.CoreHttpHandler import CoreHttpHandler
        try:
            self.server = BoundedHttpServer((host, port), CoreHttpHandler)
        except BaseException:
            self.close()
            raise
        self.server.service = self
        self.server.daemon_threads = True
        try:
            self.server.serve_forever(poll_interval=0.2)
        finally:
            self.close()

    def close(self):
        """无参数；关闭 Core HTTP 监听并释放独占锁。"""
        if self.server:
            self.server.server_close()
        self.lease.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("service", choices=CoreServiceHost.SERVICES)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int)
    parser.add_argument("--config")
    args = parser.parse_args()
    registry = ServiceCatalog(args.config)
    cfg = registry.get_service(args.service)
    service = CoreServiceHost(args.service, registry)
    import signal
    def stop_service(signum, frame):
        """signum/frame为系统退出信号；在其他线程关闭HTTP循环避免主线程死锁。"""
        if service.server:
            threading.Thread(target=service.server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, stop_service)
    signal.signal(signal.SIGINT, stop_service)
    service.serve(args.host, args.port or cfg["port"])
