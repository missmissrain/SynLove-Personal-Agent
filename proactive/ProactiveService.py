"""功能：主动行动统一服务入口。
实现：统一触发插件到期计划与 iteration 任务调度；通过 HTTP 暴露健康、状态和手动 tick，业务投递仍走插件/Channels。
注册参数：root 为项目根目录；host 默认 127.0.0.1；port 默认 8820；interval 默认 30 秒。
"""
import argparse
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from iteration.JobRegistry import JobRegistry
from iteration.Scheduler import Scheduler
from proactive.PluginSchedulerService import PluginSchedulerService
from proactive.IterationSettings import IterationSettings
from proactive.AvatarActionRegistry import AvatarActionRegistry
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.process.ServiceLease import ServiceLease
from kernel.transport.HttpJson import split_url
from kernel.transport.HttpRejection import HttpRejection


class ProactiveService:
    """主动行动服务的唯一轻量宿主。"""

    def __init__(self, root, host=None, port=None, interval=30, plugins=None, iteration=None, registry=None,
                 activation=None, presence=None):
        """root 为项目根；host/port 显式覆盖目录，0表示随机端口；registry及调度器可注入测试。"""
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
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._loop, daemon=True, name="SynLoveProactive")
        self.thread.start()
        return self

    def stop(self):
        """无参数；停止主动线程和 HTTP 服务。"""
        self.stop_event.set()
        for runtime in (self.presence, self.activation, self.iteration):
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
                "iteration": iteration, "jobs": iteration.get("jobs", []) if iteration else [],
                "lastError": self.last_error}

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
                if path == "/health":
                    return self.reply(200, {"ok": True, **service.status()})
                if path == "/v1/status":
                    return self.reply(200, {"ok": True, "value": {**service.status(), "activities": service.skill_activity()}})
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
            self.server = ThreadingHTTPServer((self.host, self.port), Handler)
            self.server.daemon_threads = False
            self.start()
            self.server.serve_forever(poll_interval=0.2)
        finally:
            self.stop_event.set()
            for runtime in (self.presence, self.activation, self.iteration):
                if runtime is not None:
                    runtime.stop()
            if self.server is not None:
                self.server.server_close()
            if self.thread is not None:
                self.thread.join()
            lease.close()


def main(argv=None):
    """解析主动服务参数并启动统一入口。"""
    parser = argparse.ArgumentParser(description="SynLove Proactive service")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--interval", type=int, default=30)
    args = parser.parse_args(argv)
    ProactiveService(Path(args.root), args.host, args.port, args.interval).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
