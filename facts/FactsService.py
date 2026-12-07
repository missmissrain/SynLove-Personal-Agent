"""功能：事实层微服务，唯一持有在场、监听、服务在线状态等事实，主进程通过固定 API 读写。

注册参数root为主项目Path、host默认回环；port默认从唯一服务目录解析，不对外网开放。
服务内部只调用各维护类（PresenceFact/ListeningFact/CapabilityTable），不直接读文件。
"""
import json
import logging
from http.server import BaseHTTPRequestHandler
from kernel.transport.HttpJson import query_values, split_url
from kernel.registry.ServiceCatalog import ServiceCatalog
from microServices.BoundedHttpServer import BoundedHttpServer

from facts.ListeningFact import listening_fact
from facts.PresenceFact import presence_fact
from fleetService.CapabilityTable import CapabilityTable

LOG = logging.getLogger("synlove.facts")


class FactsService:
    """把事实维护类包装成 HTTP API。"""

    def __init__(self, root, host="127.0.0.1", port=None, devices=None, device_store=None,
                 channel_facts=None, notifications=None):
        """root为主项目Path；host/port为监听地址；devices为采集器；device_store为Facts仓储；channel_facts为通道采集器，notifications为通知状态API。"""
        self.root = root
        self.host = host
        self.port = int(ServiceCatalog(root=root).port('facts') if port is None else port)
        self.server = None
        self.presence = presence_fact(root)
        self.listening = listening_fact(root)
        self.devices = devices
        self.device_store = device_store
        self.channel_facts = channel_facts or {}
        self.notifications = notifications

    def serve_forever(self):
        """无参数；阻塞运行 HTTP 服务。"""
        service = self

        class Handler(BaseHTTPRequestHandler):
            """仅暴露 /health 与 /v1/facts/*，其他路径一律 404。"""

            def log_message(self, fmt, *args):
                """fmt/args 为标准日志；静默，避免刷屏。"""
                return

            def _reply(self, status, payload):
                """status/payload为响应码与对象；以 UTF-8 JSON 返回。"""
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                try:
                    LOG.info("%s %s -> %d", self.command, split_url(self.path).path,
                             int(status))
                except Exception:
                    pass
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            def do_GET(self):
                """无参数；读取事实或健康状态。"""
                parsed = split_url(self.path)
                query = query_values(parsed.query)
                if parsed.path.startswith('/v1/facts/notifications'):
                    return self._notification('GET', parsed.path)
                if parsed.path == "/health":
                    return self._reply(200, {"ok": True, "service": "facts"})
                if parsed.path == "/v1/facts/presence":
                    value = service.presence.read()
                    ttl = query.get("ttl", [None])[0]
                    if ttl and value:
                        import time
                        try:
                            if time.time() - float(value.get("updatedAt") or 0) > float(ttl):
                                value = {}
                        except (TypeError, ValueError):
                            pass
                    return self._reply(200, {"ok": True, "value": value})
                if parsed.path == "/v1/facts/listening":
                    return self._reply(200, {"ok": True, "value": service.listening.read()})
                if parsed.path == "/v1/facts/services":
                    watchdog = getattr(service, "watchdog", None)
                    if watchdog is None:
                        return self._reply(503, {"ok": False, "error": "看门狗未装配"})
                    return self._reply(200, {"ok": True, "value": watchdog.snapshot()})
                if parsed.path == "/v1/facts/devices":
                    reader = getattr(service, "devices", None)
                    if reader is None:
                        return self._reply(503, {"ok": False, "error": "终端事实查询未装配"})
                    try:
                        if service.device_store is not None:
                            value = service.device_store.read()
                        else:
                            value = reader() if callable(reader) else reader
                    except Exception as error:
                        LOG.warning("终端状态查询失败：%s", type(error).__name__)
                        return self._reply(503, {"ok": False, "error": "终端状态查询失败"})
                    if not isinstance(value, dict) or not isinstance(value.get("devices"), list):
                        return self._reply(502, {"ok": False, "error": "终端事实格式无效"})
                    return self._reply(200, {"ok": True, "service": "facts", "protocol": 1,
                                             "value": value})
                if parsed.path == "/v1/facts/capabilities":
                    return self._reply(200, {"ok": True, "commands": CapabilityTable.COMMANDS,
                                             "aliases": CapabilityTable.ALIASES})
                if parsed.path.startswith("/v1/facts/channels/"):
                    name = parsed.path.rsplit("/", 1)[-1]
                    collector = service.channel_facts.get(name)
                    if collector is None:
                        return self._reply(404, {"ok": False, "error": "未找到该通道事实"})
                    try:
                        return self._reply(200, {"ok": True, "service": "facts", "protocol": 1,
                                                 "value": collector.snapshot()})
                    except Exception as error:
                        LOG.warning("通道事实读取失败：%s", type(error).__name__)
                        return self._reply(503, {"ok": False, "error": "通道事实读取失败"})
                return self._reply(404, {"ok": False, "error": "未找到该事实"})

            def do_POST(self):
                """无参数；写入事实，body 支持 value 或 section+values。"""
                parsed = split_url(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                limit = 262144 if parsed.path.startswith('/v1/facts/notifications') else 65536
                if length <= 0 or length > limit:
                    return self._reply(400, {"ok": False, "error": "请求体无效"})
                try:
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                except ValueError:
                    return self._reply(400, {"ok": False, "error": "JSON 无效"})
                if parsed.path.startswith('/v1/facts/notifications'):
                    return self._notification('POST', parsed.path, body)
                if not isinstance(body, dict):
                    return self._reply(400, {"ok": False, "error": "请求体必须是对象"})
                source = str(body.get("source") or "api")[:40]
                if parsed.path == "/v1/facts/presence":
                    if isinstance(body.get("section"), str) and isinstance(body.get("values"), dict):
                        value = service.presence.update_section(body["section"], body["values"],
                                                                source=source)
                    elif isinstance(body.get("value"), dict):
                        value = service.presence.replace(body["value"], source=source)
                    else:
                        return self._reply(400, {"ok": False, "error": "缺少 value"})
                    return self._reply(200, {"ok": True, "value": value})
                if parsed.path == "/v1/facts/listening":
                    if not isinstance(body.get("value"), dict):
                        return self._reply(400, {"ok": False, "error": "缺少 value"})
                    value = service.listening.replace(body["value"], source=source)
                    return self._reply(200, {"ok": True, "value": value})
                if parsed.path == "/v1/facts/services/check":
                    watchdog = getattr(service, "watchdog", None)
                    if watchdog is None:
                        return self._reply(503, {"ok": False, "error": "看门狗未装配"})
                    return self._reply(200, {"ok": True, "value": watchdog.check_once()})
                return self._reply(404, {"ok": False, "error": "未找到该事实"})

            def _notification(self, method, path, body=None):
                """method/path/body为通知状态请求；鉴权和仓储访问委托Facts自己的API。"""
                try:
                    if service.notifications is None:
                        from facts.notifications.NotificationApi import NotificationApi
                        service.notifications = NotificationApi(service.root)
                    status, value = service.notifications.handle(method, path, body,
                        self.headers.get('Authorization', ''), self.client_address[0])
                except Exception as error:
                    LOG.warning('通知事实不可用：%s', type(error).__name__)
                    return self._reply(503, {'ok': False, 'error': 'notification facts unavailable'})
                return self._reply(status, value)

        self.server = BoundedHttpServer((self.host, self.port), Handler)
        self.server.daemon_threads = True
        self.server.serve_forever()

    def refresh_devices(self):
        """无参数；从采集器读取终端状态并写入 Facts 自有仓储。"""
        if self.device_store is None or not callable(self.devices):
            raise RuntimeError("终端事实采集器未装配")
        return self.device_store.replace(self.devices())
