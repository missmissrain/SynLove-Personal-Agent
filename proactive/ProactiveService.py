"""功能：主动行动统一服务入口。
实现：统一触发插件计划、记忆检查与 iteration 调度；通过 HTTP 暴露健康、状态和手动 tick。
注册参数：root 为项目根目录；host/port 默认从 ServiceCatalog 解析；interval 默认 30 秒，记忆检查默认 300 秒。
"""
import argparse
import json
import logging
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from pathlib import Path

from iteration.JobRegistry import JobRegistry
from iteration.Scheduler import Scheduler
from proactive.PluginSchedulerService import PluginSchedulerService
from proactive.ProactiveResearchTick import ProactiveResearchTick
from proactive.ProactiveStateRepository import ProactiveStateRepository
from proactive.IterationSettings import IterationSettings
from proactive.AvatarActionRegistry import AvatarActionRegistry
from proactive.MemoryTickScheduler import MemoryTickScheduler
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.process.ServiceLease import ServiceLease
from kernel.transport.HttpJson import split_url
from kernel.transport.HttpRejection import HttpRejection


class ProactiveService:
    """主动行动服务的唯一轻量宿主。"""

    def __init__(self, root, host=None, port=None, interval=30, plugins=None, iteration=None, registry=None,
                 activation=None, presence=None, memory=None):
        """root 为项目根；host/port 可覆盖目录，0 为随机端口；registry 与各调度器可注入。"""
        self.root = Path(root)
        self.activation = activation
        self.presence = presence
        self.registry = registry
        configured = ((registry or ServiceCatalog(root=self.root)).get_service("proactive")
                      if host is None or port is None else {})
        self.host = configured["host"] if host is None else host
        self.port = int(configured["port"] if port is None else port)
        self.interval = max(5, int(interval))
        self.plugins = plugins or PluginSchedulerService(self.root, registry)
        self.research_state = ProactiveStateRepository(self.root)
        self.research = ProactiveResearchTick(self.root, registry, state=self.research_state)
        self.memory = memory or MemoryTickScheduler(self.root)
        self.plugin_result = None
        config = self.root / "config" / "iteration.json"
        self.iteration = iteration
        if self.iteration is None and config.is_file():
            self.iteration = Scheduler(self.root, JobRegistry(config))
        self.settings = IterationSettings(self.root, self.iteration)
        self.server = None
        self.thread = None
        self.stop_event = threading.Event()
        self.tick_lock = threading.Lock()
        self.avatar_actions = (AvatarActionRegistry(self.root)
                               if (self.root / "proactive/ActionManifest.json").is_file() else None)
        self.last_error = None

    def run_once(self):
        """无参数；提交插件计划和执行 iteration 一轮，返回各自结果。"""
        with self.tick_lock:
            self.plugin_result = self.plugins.run_once()
            iteration = None
            if self.iteration is not None:
                self.iteration._tick(time.time())
                iteration = self.iteration.status()
            self.last_error = None
            return {"plugins": self.plugin_result, "iteration": iteration, "at": time.time()}

    def _loop(self):
        """无参数；周期运行主动任务，错误隔离后继续下一轮。"""
        while not self.stop_event.is_set():
            try:
                self.run_once()
            except Exception as error:
                self.last_error = {"type": type(error).__name__, "at": time.time()}
                logging.getLogger("synlove.proactive").exception("主动调度 tick 失败")
            self.stop_event.wait(self.interval)

    def start(self):
        """无参数；启动主动调度线程，重复调用不会重复启动。"""
        if self.thread and self.thread.is_alive():
            return self
        if self.iteration is not None:
            self.iteration.recover_interrupted()
        if self.presence is None:
            from proactive.PresenceRuntime import PresenceRuntime
            self.presence = PresenceRuntime(self.root)
        if self.activation is None:
            from proactive.ActivationRuntime import ActivationRuntime
            self.activation = ActivationRuntime(self.root, registry=self.registry, routes=self.presence.routes)
        self.presence.start()
        self.activation.start()
        # 隔离宿主没有服务目录时不启动研究线程，避免后台线程在测试项目根中
        # 猜测生产模型配置并打印无意义异常；生产部署可显式开启或提供本地目录。
        research_enabled = os.environ.get("DSH_PROACTIVE_RESEARCH_ENABLED", "1") != "0"
        if research_enabled and ((self.root / "config" / "serviceConfig.json").is_file()
                                 or (self.root / "models").is_dir()):
            self.research.start()
        self.memory.start()
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="SynLoveProactive")
        self.thread.start()
        return self

    def stop(self):
        """无参数；停止主动线程和 HTTP 服务。"""
        self.stop_event.set()
        for runtime in (self.memory, self.research, self.presence, self.activation, self.iteration):
            if runtime is not None:
                runtime.stop()
        if self.server is not None:
            self.server.shutdown()

    def skill_activity(self):
        """读取所属技能目录及复盘结果，发布最近活动的固定展示字段。"""
        from skills.config.configLoader import skillReviewConfig
        from skills.store.durableFile import durableFile
        try:
            cfg = skillReviewConfig(self.root).data
        except (OSError, ValueError):
            return []
        state = durableFile().read_json(cfg["stateFile"])
        rows = []
        if state.get("last_run_at"):
            saved, staged = (len(state[key]) if isinstance(state.get(key), list) else 0
                             for key in ("last_saved", "last_staged"))
            rows.append({"id": "skill-review", "at": state["last_run_at"],
                         "text": f"技能复盘完成 · 新增 {saved} 项 · 待审 {staged} 项"})
        paths = sorted(Path(cfg["skillsDir"]).glob("*/SKILL.md"))[:200]
        return rows + [{"id": f"skill-{path.parent.name}", "at": path.stat().st_mtime * 1000,
                        "text": f"技能文件更新 · {path.parent.name}"} for path in paths if path.is_file()]

    def status(self):
        """无参数；返回主动服务和子调度器状态。"""
        iteration = self.iteration.status() if self.iteration is not None else None
        return {"service": "proactive", "protocol": 1, "running": bool(self.thread and self.thread.is_alive()),
                "pluginInterval": self.interval, "pluginSchedules": self.plugin_result,
                "researchTick": {"lastResult": self.research.last_result, "lastError": self.research.last_error},
                "memoryTick": {"lastResult": self.memory.last_result, "lastError": self.memory.last_error},
                "iteration": iteration, "jobs": iteration.get("jobs", []) if iteration else [],
                "lastError": self.last_error}

    def maintenance_round(self):
        """无参数；检查主动服务所属维护轮次及补丁档案，返回脱敏可核查状态。"""
        home = self.root / "runtime" / "nightlyMaintenance"
        path = home / "pending.json"
        if not path.is_file():
            return {"pending": False}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            round_id = data.get("round") if isinstance(data, dict) else None
            if (not isinstance(round_id, str) or round_id in (".", "..") or
                    not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", round_id)):
                raise ValueError("维护轮次标识无效")
            patch = home / round_id / "personalAgent" / "changes.patch"
            record = home / "rounds" / (round_id + ".json")
            return {"pending": True, "round": round_id,
                    "patchBytes": patch.stat().st_size if patch.is_file() else 0,
                    "recordExists": record.is_file()}
        except (OSError, ValueError) as error:
            return {"pending": True, "errorType": type(error).__name__}

    def research_status(self):
        """无参数；读取主动研究调度水位及卡片数量，供跨服务探针查询。"""
        try:
            state = self.research_state.state()
            cards = self.research_state.cards()
            return {"nextAt": state.get("next_research_at"), "cards": len(cards),
                    "pending": sum(card.get("status") == "pending" for card in cards)}
        except (OSError, ValueError, RuntimeError) as error:
            return {"errorType": type(error).__name__}

    def backup_status(self):
        """无参数；读取主动维护所属备份目录的最新压缩包和说明文件数量。"""
        base = self.root.resolve().parents[1] / "备份"
        if not base.is_dir():
            return {"available": False, "reason": "missing"}
        try:
            zips = sorted(path.name for path in base.iterdir()
                          if path.is_file() and path.suffix.lower() == ".zip")
            docs = sorted(path.name for path in base.iterdir()
                          if path.is_file() and path.suffix.lower() == ".md")
            return {"available": bool(zips and docs), "latest": zips[-1] if zips else "",
                    "docs": docs[-2:]}
        except OSError as error:
            return {"available": False, "reason": type(error).__name__}

    def serve_forever(self):
        """无参数；启动 HTTP 入口并持续提供健康/状态/tick。"""
        service = self

        class Handler(BaseHTTPRequestHandler):
            """主动服务 HTTP 协议处理器。"""

            def setup(self):
                """无参数；限制完整请求读取时间，关闭时等待真实请求线程收尾。"""
                self.request.settimeout(30)
                super().setup()

            def log_message(self, *_args):
                """关闭访问日志，避免主动服务污染业务日志。"""

            def reply(self, status, value):
                """status/value 为 HTTP 状态与 JSON 对象。"""
                body = json.dumps(value, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                """处理健康和状态查询。"""
                path = split_url(self.path).path
                if path in ("/health", "/v1/health"):
                    return self.reply(200, {"ok": True, **service.status()})
                if path == "/v1/status":
                    return self.reply(200, {"ok": True, "value": {**service.status(), "activities": service.skill_activity()}})
                if path == "/v1/maintenance/round":
                    return self.reply(200, {"ok": True, "value": service.maintenance_round()})
                if path == "/v1/research/status":
                    return self.reply(200, {"ok": True, "value": service.research_status()})
                if path == "/v1/maintenance/backups":
                    return self.reply(200, {"ok": True, "value": service.backup_status()})
                if path == '/v1/settings':
                    try:
                        return self.reply(200, {'ok': True, 'value': service.settings.controls()})
                    except (ValueError, OSError):
                        return self.reply(500, {'ok': False, 'error': '设置配置不可读取'})
                if path == '/v1/avatar/actions':
                    try:
                        return self.reply(200, service.avatar_actions.snapshot())
                    except (OSError, ValueError, KeyError, AttributeError):
                        return self.reply(503, {'ok': False, 'error': '动作清单不可读取'})
                if path == "/v1/jobs":
                    jobs = service.iteration.registry.list() if service.iteration is not None else []
                    return self.reply(200, {"ok": True, "jobs": jobs})
                if path == "/v1/activation":
                    return self.reply(200, {"ok": True, "value": service.activation.snapshot()})
                if path == '/v1/presence':
                    try:
                        return self.reply(200, {'ok': True, 'value': service.presence.listening.read_presence()})
                    except Exception as error:
                        return self.reply(503, {'ok': False, 'errorType': type(error).__name__})
                return self.reply(404, {"ok": False, "error": "未找到路由"})

            def do_POST(self):
                """处理手动 tick 与旧自迭代任务执行接口，共用同一调度器。"""
                self.connection.settimeout(30)
                if self.headers.get('Origin'):
                    return HttpRejection.send(self, self.reply, 403, {'ok': False})
                if service.stop_event.is_set():
                    return HttpRejection.send(self, self.reply, 503, {'ok': False, 'error': '主动服务正在停止'})
                path = split_url(self.path).path
                parts = path.strip('/').split('/')
                if path == '/v1/shutdown':
                    if self.client_address[0] not in ('127.0.0.1', '::1'):
                        return HttpRejection.send(self, self.reply, 403, {'ok': False})
                    if self.headers.get('Transfer-Encoding') or self.headers.get('Content-Length') != '2':
                        return HttpRejection.send(self, self.reply, 400, {'ok': False})
                    if self.rfile.read(2) != b'{}':
                        return HttpRejection.send(self, self.reply, 400, {'ok': False})
                    threading.Thread(target=service.stop, daemon=True).start()
                    return self.reply(200, {'ok': True, 'service': 'proactive', 'protocol': 1})
                if path == '/v1/avatar/action':
                    try:
                        size = int(self.headers.get('Content-Length') or 0)
                        if self.headers.get('Transfer-Encoding') or not 0 < size <= 8192:
                            raise ValueError('动作请求大小无效')
                        return self.reply(200, service.avatar_actions.choose_action(json.loads(self.rfile.read(size))))
                    except (ValueError, UnicodeError):
                        return self.reply(400, {'ok': False, 'error': '动作请求无效'})
                    except Exception as error:
                        return self.reply(503, {'ok': False, 'errorType': type(error).__name__})
                if path == '/v1/audio/route':
                    try:
                        size = int(self.headers.get('Content-Length') or 0)
                        if self.headers.get('Transfer-Encoding') or not 0 < size <= 8192:
                            return HttpRejection.send(self, self.reply, 400, {'ok': False})
                        data = self.rfile.read(size)
                        if len(data) != size:
                            raise ValueError('路由请求提前断开')
                        body = json.loads(data)
                        if not isinstance(body, dict):
                            raise ValueError('路由请求必须为对象')
                        ask = body.pop('askIfUncertain', False)
                        if type(ask) is not bool:
                            raise ValueError('询问开关必须为布尔值')
                        routes = service.presence.routes
                        value = routes.handle_request(body)
                        if ask and 'route' in value and 'clarification' not in value:
                            value['clarification'] = routes.ask_target(value['route'])
                        return self.reply(200, {'ok': True, 'value': value})
                    except (ValueError, UnicodeError):
                        return self.reply(400, {'ok': False, 'error': '音频路由请求无效'})
                    except Exception as error:
                        return self.reply(503, {'ok': False, 'errorType': type(error).__name__})
                if path == '/v1/research/state':
                    if self.client_address[0] not in ('127.0.0.1', '::1'):
                        return HttpRejection.send(self, self.reply, 403, {'ok': False})
                    try:
                        size = int(self.headers.get('Content-Length') or 0)
                        if self.headers.get('Transfer-Encoding') or not 0 < size <= 65536:
                            raise ValueError('主动状态请求大小无效')
                        data = self.rfile.read(size)
                        if len(data) != size:
                            raise ValueError('主动状态请求提前断开')
                        body = json.loads(data)
                        if not isinstance(body, dict) or set(body) != {'operation', 'params'}:
                            raise ValueError('主动状态请求字段无效')
                        return self.reply(200, {'ok': True, 'value': service.research_state.call(
                            body['operation'], body['params'])})
                    except (ValueError, TypeError, KeyError, UnicodeError):
                        return self.reply(400, {'ok': False, 'error': '主动状态请求无效'})
                    except (OSError, RuntimeError) as error:
                        return self.reply(503, {'ok': False, 'errorType': type(error).__name__})
                if path == '/v1/research/tick':
                    if self.client_address[0] not in ('127.0.0.1', '::1'):
                        return HttpRejection.send(self, self.reply, 403, {'ok': False})
                    if self.headers.get('Transfer-Encoding') or self.headers.get('Content-Length') != '2':
                        return HttpRejection.send(self, self.reply, 400, {'ok': False})
                    if self.rfile.read(2) != b'{}':
                        return self.reply(400, {'ok': False, 'error': '主动研究请求无效'})
                    try:
                        return self.reply(200, {'ok': True, 'value': service.research.run_once()})
                    except Exception as error:
                        service.research.last_error = {'type': type(error).__name__, 'at': time.time()}
                        return self.reply(503, {'ok': False, 'errorType': type(error).__name__})
                if path == '/v1/memory/tick':
                    if self.client_address[0] not in ('127.0.0.1', '::1'):
                        return HttpRejection.send(self, self.reply, 403, {'ok': False})
                    if self.headers.get('Transfer-Encoding') or self.headers.get('Content-Length') != '2':
                        return HttpRejection.send(self, self.reply, 400, {'ok': False})
                    if self.rfile.read(2) != b'{}':
                        return self.reply(400, {'ok': False, 'error': '记忆请求无效'})
                    try:
                        value = service.memory.run_once()
                        return self.reply(503 if value['errors'] else 200,
                                          {'ok': not value['errors'], 'value': value})
                    except Exception as error:
                        return self.reply(503, {'ok': False, 'errorType': type(error).__name__})
                job_request = len(parts) == 4 and parts[:2] == ['v1', 'jobs'] and parts[3] == 'run'
                if path == '/v1/tick' or job_request:
                    try:
                        size = int(self.headers.get('Content-Length') or 0)
                        if self.headers.get('Transfer-Encoding') or not 0 <= size <= 4096:
                            raise ValueError('任务请求大小无效')
                    except ValueError:
                        return HttpRejection.send(self, self.reply, 400, {'ok': False, 'error': '任务请求大小无效'})
                    if len(self.rfile.read(size)) != size:
                        return self.reply(400, {'ok': False, 'error': '任务请求提前断开'})
                if path == '/v1/listening':
                    try:
                        size = int(self.headers.get('Content-Length') or 0)
                        if self.headers.get('Transfer-Encoding') or not 0 < size <= 4096:
                            return HttpRejection.send(self, self.reply, 400, {'ok': False, 'error': '监听请求大小无效'})
                        data = self.rfile.read(size)
                        if len(data) != size:
                            raise ValueError('监听请求提前断开')
                        value = service.presence.listening_request(json.loads(data))
                        return self.reply(200, {'ok': True, 'value': value})
                    except (ValueError, UnicodeError):
                        return self.reply(400, {'ok': False, 'error': '监听请求无效'})
                    except Exception as error:
                        return self.reply(503, {'ok': False, 'errorType': type(error).__name__})
                if path == '/v1/settings':
                    try:
                        length = int(self.headers.get('Content-Length') or 0)
                        if not 0 < length <= 4096:
                            raise ValueError('设置请求大小无效')
                        body = json.loads(self.rfile.read(length))
                        if not isinstance(body, dict) or set(body) != {'key', 'value'}:
                            raise ValueError('设置请求字段无效')
                        return self.reply(200, service.settings.save(body['key'], body['value']))
                    except (ValueError, UnicodeError):
                        return self.reply(400, {'ok': False, 'error': '设置请求或配置格式无效'})
                    except KeyError:
                        return self.reply(404, {'ok': False, 'error': '主动任务未登记'})
                    except RuntimeError:
                        return self.reply(409, {'ok': False, 'error': '任务结果未确认或执行器正在停止'})
                    except OSError:
                        return self.reply(500, {'ok': False, 'error': '设置未确认保存，请查询当前状态'})
                if path == "/v1/activation/route":
                    length = int(self.headers.get("Content-Length") or 0)
                    if not 0 < length <= 65536:
                        return self.reply(400, {"ok": False, "error": "请求体无效"})
                    try:
                        body = json.loads(self.rfile.read(length))
                        if not isinstance(body, dict) or not isinstance(body.get("deviceId"), str):
                            raise ValueError("缺少设备标识")
                    except (ValueError, UnicodeError):
                        return self.reply(400, {"ok": False, "error": "路由请求无效"})
                    value = service.activation.fresh_route(body["deviceId"])
                    return self.reply(200, {"ok": True, "value": value})
                if path == "/v1/tick":
                    try:
                        return self.reply(200, {"ok": True, "value": service.run_once()})
                    except Exception as error:
                        service.last_error = {"type": type(error).__name__, "at": time.time()}
                        logging.getLogger("synlove.proactive").exception("手动调度 tick 失败")
                        return self.reply(503, {"ok": False, "errorType": type(error).__name__})
                if job_request:
                    if service.iteration is None:
                        return self.reply(404, {"ok": False, "error": "未配置自迭代任务"})
                    try:
                        value = service.iteration.run(parts[2], wait=False)
                    except KeyError as error:
                        return self.reply(404, {"ok": False, "error": str(error)})
                    except RuntimeError as error:
                        return self.reply(409, {"ok": False, "error": str(error)})
                    return self.reply(202, {"ok": True, "value": value})
                return self.reply(404, {"ok": False, "error": "未找到路由"})

        lease = ServiceLease(self.root / "runtime" / "proactive.lock")
        lease.acquire()
        try:
            self.server = BoundedHttpServer((self.host, self.port), Handler)
            self.server.daemon_threads = False
            self.start()
            self.server.serve_forever(poll_interval=0.2)
        finally:
            self.stop_event.set()
            for runtime in (self.memory, self.research, self.presence, self.activation, self.iteration):
                if runtime is not None:
                    runtime.stop()
            if self.server is not None:
                self.server.server_close()
            if self.thread is not None:
                self.thread.join()
            lease.close()


def main(argv=None):
    """解析主动服务参数并启动统一入口。"""
    from services.LogBus import bind, capture_stdio, install_excepthook
    root = Path(__file__).resolve().parents[1]
    logger = bind("proactive", root)
    capture_stdio("proactive", root)
    install_excepthook(logger)
    parser = argparse.ArgumentParser(description="SynLove Proactive service")
    parser.add_argument("--root", default=str(root))
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--interval", type=int, default=30)
    args = parser.parse_args(argv)
    ProactiveService(Path(args.root), args.host, args.port, args.interval).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
