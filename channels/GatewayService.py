"""功能：消息网关微服务，三个通道统一从端口收消息、统一从端口发回复。

注册参数root、host/port、agent为推理入口、senders为通道发送器；默认关闭，需在 config/channels.json 显式开启。
本服务只做路由与协议转换；发送与推理都委托给注入的实现，缺任何一方都直接报错。
"""
import base64
import hmac
import ipaddress
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from pathlib import Path
from kernel.transport.HttpJson import split_url, query_values

LOG = logging.getLogger("synlove.message")

from channels.QqCredentials import QqCredentials
from channels.WeixinCredentials import WeixinCredentials
from services.ServiceCredential import ServiceCredential
from kernel.registry.ServiceCatalog import ServiceCatalog
from channels.AsrSession import AsrSession
from channels.ChannelRegistry import ChannelRegistry
from channels.MessageGateway import MessageGateway
from channels.OfficialQqSender import OfficialQqSender
from kernel.media.QrImage import QrImage
from channels.WeixinQrLogin import WeixinQrLogin
from channels.ChannelProbeReader import ChannelProbeReader


class GatewayService:
    """HTTP 入口：/v1/inbound/{channel}、/v1/outbound、/v1/status。"""

    def __init__(self, root, host="127.0.0.1", port=None, senders=None, agent=None, notification_config=None):
        """root为主项目Path；port必须由ServiceCatalog或隔离调用方提供；senders/agent为注入的发送器与推理入口。"""
        self.root = Path(root)
        self.host = host
        if port is None:
            raise ValueError("消息网关端口必须由 ServiceCatalog 或调用方提供")
        self.port = int(port)
        self.gateway = MessageGateway(root, senders=senders, agent=agent)
        self.channels = ChannelRegistry(root)
        self.asr = AsrSession(root)
        self.weixin_login = None
        self.probes = ChannelProbeReader(self.root)
        self.weixin_lock = threading.Lock()
        self.notification_config = notification_config
        self.notification_puller = None
        self.server = None

    def qr_login(self):
        """无参数；首次微信扫码时才读取其模型配置目录，避免影响其他通道。"""
        with self.weixin_lock:
            if self.weixin_login is None:
                self.weixin_login = WeixinQrLogin(self.root)
            return self.weixin_login

    def serve_forever(self):
        """无参数；阻塞运行。"""
        service = self

        class Handler(BaseHTTPRequestHandler):
            """只暴露固定路由。"""

            def log_message(self, fmt, *args):
                """静默访问日志，避免刷屏。"""
                return

            def _reply(self, status, payload):
                """status/payload为响应；UTF-8 JSON。"""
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

            def _local_admin_request(self):
                """无参数；只接受通道管理客户端的本机请求。"""
                host = self.headers.get("Host", "").split(":")[0].lower()
                return host in ("localhost", "127.0.0.1") and not self.headers.get("Origin") and self.client_address[0] == "127.0.0.1"

            def do_GET(self):
                """无参数；健康检查与状态。"""
                path = split_url(self.path).path
                if path in ("/health", "/v1/health"):
                    return self._reply(200, {"ok": True, "service": "channels", "protocol": 1})
                if path == "/v1/probes/recent":
                    if not self._local_admin_request() or self.headers.get("Sec-Fetch-Site"):
                        return self._reply(403, {"ok": False, "error": "通道探针仅开放本机服务"})
                    try:
                        return self._reply(200, service.probes.recent())
                    except OSError:
                        return self._reply(503, {"ok": False, "error": "通道探针不可读取"})
                if path == "/v1/probes/summary":
                    if not self._local_admin_request() or self.headers.get("Sec-Fetch-Site"):
                        return self._reply(403, {"ok": False, "error": "通道探针仅开放本机服务"})
                    try:
                        query = query_values(split_url(self.path).query)
                        since = float((query.get("since") or [""])[0])
                        if not 0 <= since <= time.time() + 60:
                            raise ValueError("起始时间无效")
                        return self._reply(200, service.probes.summary(since))
                    except ValueError:
                        return self._reply(400, {"ok": False, "error": "起始时间无效"})
                    except OSError:
                        return self._reply(503, {"ok": False, "error": "通道探针不可读取"})
                if path == "/v1/probes/trace":
                    if not self._local_admin_request() or self.headers.get("Sec-Fetch-Site"):
                        return self._reply(403, {"ok": False, "error": "通道探针仅开放本机服务"})
                    try:
                        query = query_values(split_url(self.path).query)
                        target = (query.get("delivery_id") or [""])[0]
                        limit = int((query.get("limit") or ["4000"])[0])
                        if len(target) > 128 or not 1 <= limit <= 10000:
                            raise ValueError("追踪参数无效")
                        return self._reply(200, service.probes.trace(target, limit))
                    except ValueError:
                        return self._reply(400, {"ok": False, "error": "追踪参数无效"})
                    except OSError:
                        return self._reply(503, {"ok": False, "error": "通道探针不可读取"})
                if path == "/v1/probes/repair-evidence":
                    if not self._local_admin_request() or self.headers.get("Sec-Fetch-Site"):
                        return self._reply(403, {"ok": False, "error": "通道探针仅开放本机服务"})
                    try:
                        return self._reply(200, service.probes.repair_evidence())
                    except OSError:
                        return self._reply(503, {"ok": False, "error": "通道探针不可读取"})
                if path == "/v1/credentials/status":
                    if not self._local_admin_request() or self.headers.get("Sec-Fetch-Site"):
                        return self._reply(403, {"ok": False, "error": "通道凭据状态仅开放本机服务"})
                    try:
                        return self._reply(200, {"ok": True,
                            "weixin": bool(WeixinCredentials(service.root).local_tokens()),
                            "qq": bool(QqCredentials(service.root).read())})
                    except (OSError, ValueError):
                        return self._reply(503, {"ok": False, "error": "通道凭据状态不可读取"})
                if path == "/v1/qq/bot":
                    if not self._local_admin_request():
                        return self._reply(403, {"ok": False, "error": "QQ 管理查询仅开放本机"})
                    try:
                        bot = OfficialQqSender(service.root / "config/secrets.json", "")
                        return self._reply(200, bot.bot_status())
                    except (ValueError, OSError):
                        return self._reply(503, {"ok": False, "error": "QQ 凭据暂不可读取"})
                if path == "/v1/qq/qr":
                    if not self._local_admin_request() or self.headers.get("Sec-Fetch-Site"):
                        return self._reply(403, {"ok": False, "error": "QQ 二维码仅开放本机服务"})
                    try:
                        status = OfficialQqSender(service.root / "config/secrets.json", "").bot_status()
                        content = status.get("bot", {}).get("share_url")
                        return self._reply(200, {"png": QrImage.render(content) if content else "", **status})
                    except (ValueError, OSError, ImportError, RuntimeError):
                        return self._reply(503, {"ok": False, "error": "QQ 二维码暂不可生成"})
                if path == "/v1/weixin/qr/status":
                    if not self._local_admin_request() or self.headers.get("Sec-Fetch-Site"):
                        return self._reply(403, {"ok": False, "error": "微信扫码仅开放本机服务"})
                    query = query_values(split_url(self.path).query)
                    try:
                        value = service.qr_login().poll((query.get("qrcode") or [""])[0],
                                                        (query.get("verify_code") or [None])[0])
                        return self._reply(200, value)
                    except (ValueError, RuntimeError, OSError) as error:
                        return self._reply(503, {"ok": False, "error": str(error)[:160]})
                if path == "/v1/activity":
                    activity = getattr(service, "activity", None)
                    busy = bool(activity is not None and activity.is_set())
                    return self._reply(200, {"ok": True, "busy": busy})
                if path == "/v1/status":
                    value = service.gateway.status()
                    try:
                        value["channels"] = service.channels.snapshot()
                    except Exception as error:
                        value["channels"] = {"error": type(error).__name__}
                    return self._reply(200, {"ok": True, "value": value})
                return self._reply(404, {"ok": False, "error": "未找到该路由"})

            def do_POST(self):
                """无参数；入站消息与主动外发。"""
                parsed = split_url(self.path)
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    return self._reply(400, {"ok": False, "error": "请求体长度无效"})
                if not 0 < length <= 262144:
                    return self._reply(400, {"ok": False, "error": "请求体无效"})
                try:
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                except ValueError:
                    return self._reply(400, {"ok": False, "error": "JSON 无效"})
                try:
                    if parsed.path == "/v1/shutdown":
                        if not self._local_admin_request() or self.headers.get("Sec-Fetch-Site") or body:
                            return self._reply(403, {"ok": False, "error": "通道关闭请求被拒绝"})
                        threading.Thread(target=service.server.shutdown, daemon=True).start()
                        return self._reply(200, {"ok": True, "service": "channels", "protocol": 1})
                    if parsed.path == "/v1/qq/bot":
                        if not self._local_admin_request() or self.headers.get("Sec-Fetch-Site"):
                            return self._reply(403, {"ok": False, "error": "QQ 管理写入仅开放本机服务"})
                        return self._reply(200, QqCredentials(service.root).save(body))
                    if parsed.path == "/v1/weixin/qr":
                        if not self._local_admin_request() or self.headers.get("Sec-Fetch-Site"):
                            return self._reply(403, {"ok": False, "error": "微信扫码仅开放本机服务"})
                        return self._reply(200, service.qr_login().begin())
                    if parsed.path == "/v1/notifications":
                        # 先有界读取请求体，避免Windows关闭未读请求时复位连接丢失401；鉴权前不访问Facts。
                        cfg = service.notification_config
                        if cfg is None:
                            cfg = ServiceCatalog(root=service.root).get_service("channels")
                        key = ServiceCredential.resolve_key(cfg)
                        if key and not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + key):
                            return self._reply(401, {"ok": False, "error": "unauthorized"})
                        if not key and not ipaddress.ip_address(self.client_address[0]).is_loopback:
                            return self._reply(403, {"ok": False, "error": "notification API requires authentication"})
                        if not isinstance(body, dict) or set(body) != {"text", "key"}:
                            raise ValueError("通知入队参数无效")
                        value = service.gateway.relay.enqueue(body["text"], body["key"])
                        if service.notification_puller is not None:
                            service.notification_puller.notify()
                        return self._reply(200, {"ok": True, "service": "channels", "protocol": 1, "value": value})
                    if parsed.path == "/v1/inbound/voice":
                        inbound = getattr(service.gateway, "voice_inbound", None)
                        if inbound is None:
                            return self._reply(501, {"ok": False, "error": "语音入站未装配"})
                        raw = base64.b64decode(body.get("audioBase64") or "")
                        value = inbound.transcribe_and_reply(
                            raw, body.get("session", ""), body.get("device", ""),
                            body.get("name", "input.wav"))
                        return self._reply(200, {"ok": True, "channel": "voice", "value": value})
                    if parsed.path.startswith("/v1/inbound/"):
                        channel = parsed.path.rsplit("/", 1)[-1]
                        body["channel"] = channel
                        value = service.gateway.handle_inbound(body)
                        return self._reply(200, value)
                    if parsed.path == "/v1/asr/open":
                        try:
                            value = service.asr.open()
                        except Exception as error:
                            return self._reply(503, {"ok": False, "error": str(error)[:200]})
                        return self._reply(200, value)
                    if parsed.path == "/v1/asr/close":
                        return self._reply(200, {"ok": True})
                    if parsed.path == "/v1/initiative":
                        executor = getattr(service, "initiative", None)
                        if executor is None:
                            return self._reply(501, {"ok": False, "error": "主动投递未装配"})
                        return self._reply(200, {"ok": True, "value": executor.deliver(body)})
                    if parsed.path == "/v1/outbound":
                        meta = body.get("meta")
                        official = isinstance(meta, dict) and meta.get("officialQq") is True
                        if official:
                            if not ipaddress.ip_address(self.client_address[0]).is_loopback:
                                return self._reply(403, {"ok": False, "error": "QQ 直接投递仅开放本机"})
                            if body.get("channel") != "qq" or not isinstance(meta.get("allowWakeupFallback"), bool):
                                return self._reply(400, {"ok": False, "error": "QQ 直接投递参数无效"})
                        try:
                            value = service.gateway.dispatch_text(body.get("channel"), body.get("target", ""),
                                                                  body.get("text", ""), meta)
                        except RuntimeError as error:
                            if not official:
                                raise
                            return self._reply(200, {"ok": False, "error": str(error)[:160]})
                        return self._reply(200, {"ok": True, "dispatch": value})
                    return self._reply(404, {"ok": False, "error": "未找到该路由"})
                except (ValueError, RuntimeError) as error:
                    return self._reply(400, {"ok": False, "error": str(error)[:160]})
                except Exception as error:
                    return self._reply(500, {"ok": False, "error": type(error).__name__})

        server = BoundedHttpServer((self.host, self.port), Handler)
        self.server = server
        server.daemon_threads = True
        try:
            server.serve_forever()
        finally:
            server.server_close()

    def start(self):
        """无参数；后台线程启动。"""
        threading.Thread(target=self.serve_forever, daemon=True, name="SynLoveGateway").start()
        return self
