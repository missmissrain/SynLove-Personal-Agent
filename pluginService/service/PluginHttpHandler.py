"""功能：插件服务 HTTP 协议入口，不执行插件业务。
实现：公共 MCP、健康检查及天气适配路由统一委托应用层。
注册参数：service 为 PluginService，由服务器通过 partial 注入；请求上限 1MiB。
"""
import json
import logging
import hmac
from http.server import BaseHTTPRequestHandler
from pluginService.plugins.weather.WeatherHttp import WeatherHttp


class PluginHttpHandler(BaseHTTPRequestHandler):
    """处理传输、请求体和响应；注册与调用由公共层承担。"""

    def __init__(self, *args, service, **kwargs):
        """service 为唯一服务实例；其余参数为标准 HTTP 处理器参数。"""
        self.service = service
        super().__init__(*args, **kwargs)

    def log_message(self, fmt, *args):
        """fmt/args 为默认访问日志；由统一响应日志替代。"""
        return

    def _reply(self, status, payload):
        """status 为状态码；payload 为 JSON，None 表示通知空响应。"""
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        logging.getLogger("synlove.plugins").info(
            "%s %s -> %d", self.command, self.path.partition("?")[0], status)
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def do_GET(self):
        """无参数；读取健康状态或天气适配路由。"""
        path, _, query = self.path.partition("?")
        if path in ("/v1/snapshot/reminders", "/v1/snapshot/digest"):
            if self.service.token and not hmac.compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + self.service.token):
                return self._reply(401, {"ok": False, "error": "插件服务鉴权失败"})
            if self.headers.get("Origin"):
                return self._reply(403, {"ok": False, "error": "不接受浏览器跨源插件调用"})
            name = path.rsplit("/", 1)[1]
            try:
                data = self.service.app.invoke("news" if name == "digest" else name, "snapshot", {})
                return self._reply(200, {"service": name, "protocol": 1, **data})
            except Exception as error:
                return self._reply(503, {"ok": False, "errorType": type(error).__name__})
        if path == "/health":
            return self._reply(200, {"ok": True, "service": "plugins",
                                    "protocol": 1,
                                    "count": len(self.service.mcp.app.loader.enabled())})
        if path in ("/health/crawler", "/health/coding", "/health/music"):
            name = path.rsplit("/", 1)[1]
            try:
                ready = self.service.app.plugin(name).health() is True
                return self._reply(200 if ready else 503, {"ok": ready, "service": "plugins", "plugin": name})
            except Exception as error:
                return self._reply(503, {"ok": False, "service": "plugins", "plugin": name,
                                         "error": type(error).__name__})
        if path in (WeatherHttp.FORECAST, WeatherHttp.SEARCH):
            return self._reply(*WeatherHttp(self.service.mcp).handle(path, query))
        return self._reply(404, {"ok": False, "error": "未找到该路由"})

    def do_POST(self):
        """无参数；校验传输后交给 MCP 层或记忆管理接口。"""
        path = self.path.partition("?")[0]
        if self.service.token and not hmac.compare_digest(
                self.headers.get("Authorization", ""), "Bearer " + self.service.token):
            return self._reply(401, {"ok": False, "error": "插件服务鉴权失败"})
        if self.headers.get("Origin"):
            return self._reply(403, {"ok": False, "error": "不接受浏览器跨源插件调用"})
        if path == "/shutdown":
            self._reply(200, {"ok": True, "service": "plugins"})
            if self.service.server:
                import threading
                threading.Thread(target=self.service.server.shutdown, daemon=True).start()
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= 1048576:
                raise ValueError("请求体无效")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeError):
            return self._reply(400, {"ok": False, "error": "请求体或 JSON 无效"})
        if path == "/mcp":
            result = self.service.mcp.handle(body)
            return self._reply(202 if result is None else 200, result)
        if path == "/v1/schedule/tick":
            if not isinstance(body, dict) or body.get("plugin") not in ("reminders", "news"):
                return self._reply(400, {"ok": False, "error": "plugin 必须是 reminders 或 news"})
            try:
                return self._reply(200, self.service.schedule.tick(body["plugin"]))
            except Exception as error:
                return self._reply(503, {"ok": False, "errorType": type(error).__name__})
        if path == "/v1/memory/admin":
            if not isinstance(body, dict):
                return self._reply(400, {"ok": False, "error": "管理参数必须是对象"})
            try:
                value = self.service.admin_memory(body)
                return self._reply(200, {"ok": True, "value": value})
            except (KeyError, ValueError) as error:
                return self._reply(400, {"ok": False, "error": str(error)[:160]})
            except Exception as error:
                return self._reply(503, {"ok": False, "error": type(error).__name__})
        return self._reply(404, {"ok": False, "error": "未找到该路由"})
