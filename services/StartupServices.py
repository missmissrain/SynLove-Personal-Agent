"""功能：核心就绪后预热已登记的可选服务。
实现：独立进程并行确认受管服务；RSSHub 通过插件管理接口启动，每项失败独立记录。
注册参数：root 为工程根目录；沿用启动器传入的环境，未登记的服务不自行猜测地址。
"""

import concurrent.futures
import errno
import json
import os
import sys
import time
import urllib.error
from pathlib import Path

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kernel.process.ProcessLaunch import console_python  # noqa: E402
from kernel.process.ProcessManager import ProcessManager  # noqa: E402
from kernel.process.ProcessSpec import ProcessSpec  # noqa: E402
from kernel.transport.HttpJson import JsonHttpClient  # noqa: E402
from kernel.security.ServiceCredential import ServiceCredential  # noqa: E402
from facts.FactsClient import FactsClient  # noqa: E402


class StartupServices:
    """单实例后台预热；用户停止系统后不再拉起新的服务。"""

    def __init__(self, root):
        """root为代码目录；使用统一服务管理器和启动锁。"""
        self.root = Path(root)

    def detach_start(self, env):
        """env为启动器已同步的环境；派生有独立日志的预热进程，返回PID。"""
        target = self.root / "runtime" / "optional-startup.log"
        target.parent.mkdir(parents=True, exist_ok=True)
        # 用 python.exe + CREATE_NO_WINDOW（不是 pythonw/DETACHED）：
        # 预热进程随后会拉起插件 MCP 与 Core 宿主，统一由 ProcessManager 管理日志和窗口。
        child = ProcessManager(self.root).spawn(ProcessSpec(
            name="optional-startup",
            command=[console_python(), "-u", str(Path(__file__).resolve())],
            cwd=self.root,
            env=env,
            log_path=target,
        ))
        return child.pid

    def start_rsshub(self, manager, registry):
        """manager 为受管服务启动器、registry 为目录；确认插件可用后请求唯一 RSSHub 管理入口。"""
        manager.ensure_service("plugins")
        config = registry.get_service("plugins")
        client = JsonHttpClient(config["baseURL"], token=ServiceCredential.resolve_key(config), timeout=25)
        result = client.request_json("POST", "/v1/rsshub/ensure", {})
        if not result.get("ok") or not result.get("state"):
            raise RuntimeError("RSSHub 插件管理回执无效")
        return result["state"]

    def run_services(self):
        """无参数；持有预热锁并行启动配套服务；失败保留具体状态，绝不补拉远程服务。"""
        from kernel.process.ServiceLease import ServiceLease
        from microServices.ServiceManager import ServiceManager
        from kernel.registry.ServiceCatalog import ServiceCatalog
        import start_stack
        registry = ServiceCatalog(root=self.root)
        manager = ServiceManager(self.root, registry)
        runtime = self.root / "runtime"
        lock = ServiceLease(runtime / "optional-startup.lock")
        try:
            lock.acquire()
        except RuntimeError:
            return 0
        try:
            calls = {
                "core": lambda: manager.ensure_service("core"),
                "console": lambda: self.start_console_service(manager),
                "plugins": lambda: manager.ensure_service("plugins"),
                "proactive": lambda: self.start_proactive_service(dict(os.environ), registry),
                "terminal": lambda: self.start_terminal_service(dict(os.environ), registry),
                "opencode": lambda: start_stack.ensure_opencode_server(dict(os.environ)),
                "rsshub": lambda: self.start_rsshub(manager, registry),
                "guard": lambda: start_stack.ensure_guard_service(dict(os.environ)),
                "taskreport": lambda: start_stack.ensure_task_report(dict(os.environ)),
                "voice": lambda: start_stack.ensure_voice_gateway(dict(os.environ)),
            }
            # 这些是轻量 API 宿主；模型权重仍按需加载，远程端点仍只由部署方管理。
            for name in ("session",):
                calls[name] = lambda service=name: manager.ensure_service(service)

            def start_one(item):
                """item为服务名与启动函数；只记录分类错误，详细错误留在服务自身日志中。"""
                name, call = item
                at = time.monotonic()
                # 完成汇报由统一启动器直接派生。
                if name not in ("guard", "taskreport", "voice") and registry.get_service(name)["management"] != "managed":
                    return name, {"state": "external_or_disabled", "seconds": 0}
                try:
                    if FactsClient(root=self.root).stack_status()["paused"]:
                        return name, {"state": "cancelled", "seconds": 0}
                    value = call()
                    return name, {"state": value or "ready", "seconds": round(time.monotonic() - at, 3)}
                except Exception as error:
                    print(name + ": startup failed (" + type(error).__name__ + ")", flush=True)
                    return name, {"state": "failed", "errorType": type(error).__name__,
                                  "seconds": round(time.monotonic() - at, 3)}

            with concurrent.futures.ThreadPoolExecutor(max_workers=len(calls)) as pool:
                result = dict(pool.map(start_one, calls.items()))
            (runtime / "optional-startup.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            return 0
        finally:
            lock.close()

    def start_console_service(self, manager):
        """manager 为共享服务启动器；Core 就绪后独立启动控制台 HTTP 服务。"""
        manager.ensure_service("core")
        return manager.ensure_service("console")

    def start_proactive_service(self, env, registry):
        """env 为核心环境，registry 为唯一目录；复用已有主动服务，否则启动统一入口。"""
        from kernel.transport.HttpJson import JsonHttpClient
        cfg = registry.get_service("proactive")
        if cfg["management"] != "managed":
            return {"state": "external_or_disabled"}
        try:
            health = JsonHttpClient(cfg["baseURL"].removesuffix("/v1"), timeout=2).request_json("GET", "/health")
        except OSError:
            health = None
        if health is not None:
            if health.get("ok") is not True or health.get("service") != "proactive":
                raise RuntimeError("主动服务端口已被其他服务占用")
            return {"state": "already_running"}
        target = self.root / "runtime" / "proactive-reminders.log"
        target.parent.mkdir(parents=True, exist_ok=True)
        child = ProcessManager(self.root).spawn(ProcessSpec(
            name="proactive-service",
            command=[console_python(), "-u", "-m", "proactive.ProactiveService",
                     "--root", str(self.root)], cwd=self.root, env=env, log_path=target))
        return {"pid": child.pid, "state": "started"}

    def start_terminal_service(self, env, registry):
        """env 为启动环境；registry 为统一目录；终端配置存在时独立启动并核查管理协议。"""
        from kernel.transport.HttpJson import JsonHttpClient
        from terminalService.TerminalServerConfig import TerminalServerConfig

        if not (self.root / "config/terminalConnection.json").is_file():
            return {"state": "not_configured"}
        private = TerminalServerConfig(self.root).read()
        cfg = registry.get_service("terminal")
        if int(private.get("adminPort", cfg["port"])) != cfg["port"]:
            raise ValueError("终端管理端口与 ServiceCatalog 不一致")
        client = JsonHttpClient(cfg["baseURL"], token=private["adminToken"], timeout=2)

        def healthy():
            """无参数；仅在明确拒绝连接时返回 False，其余协议错误显式失败。"""
            try:
                value = client.request_json("GET", "/v1/health")
            except urllib.error.URLError as error:
                reason = error.reason
                if getattr(reason, "errno", None) == errno.ECONNREFUSED or getattr(reason, "winerror", None) == 10061:
                    return False
                raise
            if (value.get("ok") is not True or value.get("protocol") != "synlove-terminal-v1"
                    or value.get("owner") != "terminalService"):
                raise RuntimeError("终端管理端口由旧实例或其他服务占用")
            return True

        if healthy():
            return {"state": "already_running"}
        target = self.root / "runtime" / "terminal-service.log"
        process = ProcessManager(self.root)
        child = process.spawn(ProcessSpec(
            name="terminal-service",
            command=[console_python(), "-u", str(self.root / "terminalService/RunTerminalService.py"),
                     "--root", str(self.root)], cwd=self.root, env=env, log_path=target))
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if child.poll() is not None:
                    raise RuntimeError("终端服务进程提前退出")
                if healthy():
                    return {"pid": child.pid, "state": "started"}
                time.sleep(.2)
            raise TimeoutError("终端服务未在十秒内就绪")
        except BaseException:
            process.stop("terminal-service")
            raise


if __name__ == "__main__":
    project = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(project))
    raise SystemExit(StartupServices(project).run_services())
