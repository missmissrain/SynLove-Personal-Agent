"""功能：事实层微服务，唯一持有在场、监听、服务在线状态等事实，主进程通过固定 API 读写。

注册参数root为主项目Path、host默认回环；port默认从唯一服务目录解析，不对外网开放。
服务内部只调用所属事实维护类，不读取终端能力表。
"""
import hmac
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler
from kernel.transport.HttpJson import query_values, split_url
from kernel.registry.ServiceCatalog import ServiceCatalog
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from kernel.transport.HttpRejection import HttpRejection

from facts.ListeningFact import listening_fact
from facts.PresenceFact import presence_fact
from facts.DesktopOpeningState import DesktopOpeningState
from facts.qq.QqStateRpc import handle as handle_qq_state
from facts.weixin.StateRpc import handle as handle_weixin_state

LOG = logging.getLogger("synlove.facts")


class FactsService:
    """把事实维护类包装成 HTTP API。"""

    def __init__(self, root, host="127.0.0.1", port=None, devices=None, device_store=None,
                 channel_facts=None, notifications=None, observation=None, observation_writer=None, observation_key=""):
        """root为主项目Path；host/port为监听地址；devices为采集器；device_store为Facts仓储；channel_facts为通道采集器，notifications为通知状态API。"""
        self.root = root
        self.host = host
        self.port = int(ServiceCatalog(root=root).port('facts') if port is None else port)
        self.server = None
        self.presence = presence_fact(root)
        self.listening = listening_fact(root)
        self.desktop_opening = DesktopOpeningState(root)
        self.devices = devices
        self.device_store = device_store
        self.channel_facts = channel_facts or {}
        self.notifications = notifications
        self.observation = observation
        self.observation_writer, self.observation_key = observation_writer, observation_key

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
                if parsed.path.startswith(("/v1/facts/channels/weixin/operations/", "/v1/facts/channels/qq/operations/")):
                    return self._channel_operation("rpc_status", parsed.path.rsplit("/", 1)[-1], parsed.path.split("/")[4])
                if parsed.path == "/v1/facts/channels/weixin/status":
                    return self._channel_operation("status", {})
                if parsed.path == "/v1/facts/channels/inbound-audit":
                    return self._channel_operation("audit", query)
                action = {"/v1/facts/observations": "list", "/v1/facts/observations/detail": "detail",
                          "/v1/facts/observations/trends": "trends", "/v1/facts/usage": "usage", "/v1/facts/logs": "logs"}.get(parsed.path)
                if action:
                    return self._observation(action, {key: values[0] for key, values in query.items()})
                if parsed.path.startswith('/v1/facts/notifications'):
                    return self._notification('GET', parsed.path)
                if parsed.path in ("/health", "/v1/health"):
                    return self._reply(200, {"ok": True, "service": "facts", "protocol": 1})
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
                if parsed.path == "/v1/facts/stack":
                    return self._stack_operation("snapshot", {})
                if parsed.path == "/v1/facts/channels/qq/events":
                    query = query_values(parsed.query)
                    try:
                        return self._channel_operation("events", {"action": "pending",
                            "account": query.get("account", [""])[0], "limit": int(query.get("limit", ["32"])[0])}, "qq")
                    except (ValueError, IndexError):
                        return self._reply(400, {"ok": False, "error": "QQ入站查询无效"})
                if parsed.path == "/v1/facts/devices":
                    if service.device_store is None:
                        return self._reply(503, {"ok": False, "error": "终端事实查询未装配"})
                    try:
                        value = service.device_store.read()
                    except Exception as error:
                        LOG.warning("终端状态查询失败：%s", type(error).__name__)
                        return self._reply(503, {"ok": False, "error": "终端状态查询失败"})
                    return self._reply(200, {"ok": True, "service": "facts", "protocol": 1,
                                             "value": value})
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
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    return HttpRejection.send(self, self._reply, 400, {"ok": False, "error": "请求体长度无效"})
                limit = {"/v1/facts/observations/score": 8192}.get(parsed.path, 65536)
                if parsed.path.startswith('/v1/facts/notifications'):
                    limit = 262144
                if length <= 0 or length > limit:
                    return HttpRejection.send(self, self._reply, 400, {"ok": False, "error": "请求体无效"})
                try:
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                except ValueError:
                    return self._reply(400, {"ok": False, "error": "JSON 无效"})
                if parsed.path.startswith('/v1/facts/notifications'):
                    return self._notification('POST', parsed.path, body)
                if not isinstance(body, dict):
                    return self._reply(400, {"ok": False, "error": "请求体必须是对象"})
                if parsed.path == "/v1/shutdown":
                    if body or self.client_address[0] not in ("127.0.0.1", "::1") or self.headers.get("Origin"):
                        return self._reply(403, {"ok": False, "error": "事实服务关闭请求被拒绝"})
                    threading.Thread(target=service.server.shutdown, daemon=True).start()
                    return self._reply(200, {"ok": True, "service": "facts", "protocol": 1})
                if parsed.path == "/v1/facts/desktop-opening":
                    return self._desktop_opening(body)
                if parsed.path in ("/v1/facts/channels/weixin/rpc", "/v1/facts/channels/qq/rpc"):
                    if not isinstance(body.get("message"), dict) or not isinstance(body.get("requestId"), str):
                        return self._reply(400, {"ok": False, "error": "微信 RPC 请求无效"})
                    return self._channel_operation("rpc", body, parsed.path.split("/")[4])
                if parsed.path == "/v1/facts/observations/events":
                    return self._append_observation(body)
                if parsed.path == "/v1/facts/channels/weixin/notification-preference":
                    if set(body) != {"target", "enabled"}:
                        return self._reply(400, {"ok": False, "error": "无效通知设置"})
                    return self._channel_operation("preference", body)
                if parsed.path == "/v1/facts/channels/weixin/maintenance":
                    if body and (set(body) != {"cleanup", "preview"}
                                 or body["cleanup"] not in ("nonterminal", "debug", "startup")
                                 or not isinstance(body["preview"], bool)
                                 or (body["cleanup"] == "startup" and body["preview"])):
                        return self._reply(400, {"ok": False, "error": "微信清理参数无效"})
                    return self._channel_operation("maintenance", body)
                if parsed.path == "/v1/facts/observations/score":
                    return self._observation("score", body)
                source = str(body.get("source") or "api")[:40]
                if parsed.path in ("/v1/facts/presence", "/v1/facts/listening"):
                    return self._write_fact(parsed.path, body, source)
                if parsed.path == "/v1/facts/services/check":
                    watchdog = getattr(service, "watchdog", None)
                    if watchdog is None:
                        return self._reply(503, {"ok": False, "error": "看门狗未装配"})
                    return self._reply(200, {"ok": True, "value": watchdog.check_once()})
                if parsed.path.startswith("/v1/facts/stack/"):
                    return self._stack_operation(parsed.path.rsplit("/", 1)[-1], body)
                if parsed.path == "/v1/facts/channels/qq/events":
                    return self._channel_operation("events", body, "qq")
                return self._reply(404, {"ok": False, "error": "未找到该事实"})

            def _write_fact(self, path, body, source):
                """path 为事实路由，body 和 source 为写入内容与来源；持久化后返回回执。"""
                presence = path == "/v1/facts/presence"
                store = service.presence if presence else service.listening
                try:
                    if presence and isinstance(body.get("section"), str) and isinstance(body.get("values"), dict):
                        value = store.update_section(body["section"], body["values"], source=source)
                    elif isinstance(body.get("value"), dict):
                        value = store.replace(body["value"], source=source)
                    else:
                        return self._reply(400, {"ok": False, "error": "缺少 value"})
                except OSError as error:
                    LOG.error("事实写入失败 path=%s error=%s", path, type(error).__name__)
                    return self._reply(503, {"ok": False, "error": "事实写入失败"})
                return self._reply(200, {"ok": True, "value": value})

            def _desktop_opening(self, body):
                """body 为固定开屏动作与会话；只接受本机服务调用并返回 Facts 决策。"""
                host = self.headers.get("Host", "").split(":")[0].lower()
                if (self.client_address[0] != "127.0.0.1" or host not in ("127.0.0.1", "localhost")
                        or self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site")):
                    return self._reply(403, {"ok": False, "error": "仅允许本机服务调用"})
                if set(body) != {"action", "session"}:
                    return self._reply(400, {"ok": False, "error": "开屏状态参数无效"})
                try:
                    if body["action"] == "open":
                        value = service.desktop_opening.open(body["session"])
                    elif body["action"] == "inactive":
                        value = service.desktop_opening.inactive(body["session"])
                    else:
                        raise ValueError("开屏动作无效")
                except ValueError as error:
                    return self._reply(400, {"ok": False, "error": str(error)})
                except OSError:
                    return self._reply(503, {"ok": False, "error": "开屏状态不可保存"})
                return self._reply(200, {"ok": True, "service": "facts", "protocol": 1, "value": value})

            def _stack_operation(self, action, body):
                """action 为固定守护操作，body 为配置或启停参数；只接受本机服务调用。"""
                host = self.headers.get("Host", "").split(":")[0].lower()
                if (self.client_address[0] != "127.0.0.1" or host not in ("127.0.0.1", "localhost")
                        or self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site")):
                    return self._reply(403, {"ok": False, "error": "仅允许本机服务调用"})
                guardian = getattr(service, "stack_guardian", None)
                if guardian is None:
                    return self._reply(503, {"ok": False, "error": "整栈守护未装配"})
                try:
                    if action == "snapshot":
                        result = guardian.snapshot()
                    elif action == "startup":
                        if set(body) - {"mode", "revision"}:
                            raise ValueError("启动事实参数无效")
                        result = guardian.startup_state(body.get("mode"), body.get("revision"))
                    elif action == "config":
                        result = guardian.set_config(body)
                    elif action == "pause":
                        if set(body) - {"reason", "minutes", "persist"}:
                            raise ValueError("暂停参数无效")
                        minutes = body.get("minutes", 60)
                        if (isinstance(minutes, bool) or not isinstance(minutes, (int, float))
                                or not 0 < minutes <= 5256000):
                            raise ValueError("暂停时长无效")
                        if not isinstance(body.get("persist", True), bool):
                            raise ValueError("暂停持久化参数无效")
                        result = guardian.pause(str(body.get("reason") or "手动暂停"), int(minutes * 60000),
                                                persist=body.get("persist", True))
                    elif action == "resume":
                        result = guardian.resume()
                    elif action == "ping":
                        result = guardian.note_page_ping()
                    elif action == "check":
                        result = guardian.check_once("手动")
                    elif action == "control":
                        if set(body) - {"action", "reason"} or "action" not in body:
                            raise ValueError("整栈操作参数无效")
                        if body["action"] == "recover" and not isinstance(body.get("reason"), str):
                            raise ValueError("恢复原因无效")
                        result = guardian.control(body["action"], body.get("reason", ""))
                    else:
                        return self._reply(404, {"ok": False, "error": "未知整栈操作"})
                except (ValueError, TypeError) as error:
                    return self._reply(400, {"ok": False, "error": str(error)})
                except Exception as error:
                    LOG.warning("整栈操作失败：%s", type(error).__name__)
                    return self._reply(503, {"ok": False, "error": "整栈操作失败"})
                return self._reply(200, result)

            def _channel_operation(self, action, args, channel="weixin"):
                """action 为操作类型，args 为解析参数，channel 为状态协议所属通道。"""
                host = self.headers.get("Host", "").split(":")[0].lower()
                if (self.client_address[0] != "127.0.0.1" or host not in ("127.0.0.1", "localhost")
                        or self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site")):
                    return self._reply(403, {"ok": False, "error": "仅允许本机服务调用"})
                collector = service.channel_facts.get("qq" if channel == "qq" else "connections")
                if collector is None:
                    return self._reply(503, {"ok": False, "error": "通道事实未装配"})
                try:
                    if action == "events" and channel == "qq":
                        method = {"accept": "accept", "pending": "pending", "ack": "acknowledge"}.get(args.get("action"))
                        if method is None or set(args) - {"action", "account", "event", "id", "limit"}:
                            raise ValueError("QQ入站操作无效")
                        value = getattr(collector.repository.ingress, method)(args)
                    elif action in ("rpc", "rpc_status"):
                        if collector.operations is None:
                            return self._reply(503, {"ok": False, "error": "微信状态账本未装配"})
                        if action == "rpc_status":
                            value = collector.operations.get(args)
                            return self._reply(200 if value else 404, value or {"error": "操作不存在"})
                        key, message = args["requestId"], args["message"]
                        prior = collector.operations.begin(key, message)
                        if prior is not None:
                            return self._reply(200, prior)
                        handler = handle_qq_state if channel == "qq" else handle_weixin_state
                        result = handler(message, collector.repository)
                        collector.operations.finish(key, result)
                        return self._reply(200, {"id": key, "state": "done", "result": result})
                    elif action == "audit":
                        hours = float(args.get("hours", ["24"])[0])
                        probe = args.get("probe", ["0"])[0]
                        if not 0 < hours <= 24 * 365 or probe not in ("0", "1"):
                            raise ValueError("审计参数无效")
                        value = collector.audit(hours, probe == "1")
                    elif action == "maintenance":
                        value = collector.maintain_weixin(**args)
                    elif action == "status":
                        value = collector.state_diagnostics()
                    else:
                        value = collector.set_notification_preference(**args)
                except ValueError:
                    return self._reply(400, {"ok": False, "error": "通道参数无效"})
                except Exception as error:
                    LOG.warning("通道操作失败：%s", type(error).__name__)
                    return self._reply(503, {"ok": False, "error": "通道操作失败"})
                return self._reply(200, {"ok": True, "service": "facts", "protocol": 1, "value": value})

            def _append_observation(self, body):
                """body.record 为脱敏观测。接收专用密钥认证的写入。"""
                token = self.headers.get("Authorization", "").encode("utf-8")
                expected = ("Bearer " + service.observation_key).encode("utf-8")
                if self.headers.get("Origin") or not service.observation_key or not hmac.compare_digest(token, expected):
                    return self._reply(403, {"error": "观测写入鉴权失败"})
                if service.observation_writer is None:
                    return self._reply(503, {"error": "观测仓储未装配"})
                try:
                    value = service.observation_writer.append(body)
                except ValueError as error:
                    return self._reply(400, {"error": str(error)})
                except Exception as error:
                    LOG.warning("观测写入失败：%s", type(error).__name__)
                    return self._reply(503, {"error": "观测仓储不可用"})
                return self._reply(200, value)

            def _observation(self, action, args):
                """action/args 为固定观测操作和参数，仅接受本机服务调用。"""
                host = (self.headers.get("Host") or "").split(":", 1)[0].lower()
                if (host not in ("127.0.0.1", "localhost") or self.client_address[0] != "127.0.0.1"
                        or self.headers.get("Origin")):
                    return self._reply(403, {"error": "观测接口仅接受本机服务请求"})
                if service.observation is None:
                    return self._reply(503, {"error": "观测服务未装配"})
                try:
                    value = service.observation.call(action, args)
                except ValueError as error:
                    return self._reply(400, {"error": str(error)[:200]})
                except (OSError, RuntimeError):
                    return self._reply(503, {"error": "观测工作进程不可用"})
                return self._reply(200, value)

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
        try:
            self.server.serve_forever()
        finally:
            self.server.server_close()

    def refresh_devices(self):
        """无参数；从采集器读取终端状态并写入 Facts 自有仓储。"""
        if self.device_store is None or not callable(self.devices):
            raise RuntimeError("终端事实采集器未装配")
        return self.device_store.replace(self.devices())
