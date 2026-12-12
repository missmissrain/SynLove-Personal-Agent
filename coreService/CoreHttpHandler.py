"""Core HTTP 协议处理器。CoreHttpHandler 由有界服务器注册，Core 实例通过 server.service 注入。"""

import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler
from kernel.transport.HttpJson import query_values, split_url
from kernel.transport.HttpRejection import HttpRejection


class CoreHttpHandler(BaseHTTPRequestHandler):
    """仅解析有界HTTP请求；业务能力由外部ServiceHost持有。"""

    def log_message(self, *args):
        """args为默认访问日志参数；禁用正文和带凭据URL日志。"""
        return

    def send_json(self, code, value):
        """code为状态码；value为可序列化响应。"""
        data = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        """无参数；处理 Core 状态和只读查询。"""
        self.dispatch()

    def do_POST(self):
        """无参数；处理 Core 固定配置操作。"""
        self.dispatch()

    def dispatch(self):
        """无参数；鉴权后路由，拒绝转移编码、超限输入和未知路径。"""
        service = self.server.service
        self.connection.settimeout(30)
        try:
            origin = self.headers.get("Origin")
            host_header = self.headers.get("Host", "")
            if origin and origin not in ("http://" + host_header, "https://" + host_header):
                return HttpRejection.send(self, self.send_json, 403, {"error": "cross-origin requests denied"})
            if service.key and not hmac.compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + service.key):
                return HttpRejection.send(self, self.send_json, 401, {"error": "unauthorized"})
            if not service.key:
                hostname = split_url("http://" + self.headers.get("Host", "")).hostname
                if hostname not in ("127.0.0.1", "localhost", "::1"):
                    return HttpRejection.send(self, self.send_json, 403, {"error": "invalid host"})
            if self.headers.get("Transfer-Encoding"):
                return self.send_json(400, {"error": "chunked requests unsupported"})
            route = split_url(self.path)
            query = query_values(route.query)
            size = int(self.headers.get('Content-Length', '0'))
            data = b''
            if self.command == 'POST':
                if not 0 <= size <= 1024 * 1024:
                    return self.send_json(413, {'error': 'request too large'})
                data = self.rfile.read(size)
                if len(data) != size:
                    raise ValueError('请求提前断开')
            if self.command == "GET" and route.path == "/v1/core-status" and service.name == "core":
                import socket
                core = service.registry.get_service("core")
                channels = service.registry.get_service("channels")
                status = {}
                for label, endpoint in (("harness", core.get("webURL")),
                                        ("inject", channels.get("weixinAdminURL"))):
                    if not endpoint:
                        raise ValueError(label + " 地址未在 ServiceCatalog 登记")
                    port = split_url(endpoint).port
                    if port is None:
                        raise ValueError(label + " 地址缺少端口")
                    with socket.socket() as probe:
                        probe.settimeout(1)
                        status[label] = probe.connect_ex(("127.0.0.1", port)) == 0
                return self.send_json(200, status)
            if self.command == "GET" and route.path == "/v1/core/tasks" and service.name == "core":
                return self.send_json(200, {"ok": True, "value": service.query_tasks(query)})
            if self.command == "GET" and route.path == "/v1/core/session-transcript" and service.name == "core":
                return self.send_json(200, {"ok": True, "value": service.query_session_transcript(query)})
            if route.path == "/v1/core/reasoning" and service.name == "core":
                if self.command == "GET":
                    return self.send_json(200, {"ok": True, "controls": service.settings.list_controls()})
                if self.command == "POST":
                    body = json.loads(data)
                    return self.send_json(200, service.settings.save_reasoning(body["role"], body["value"]))
            if route.path == "/v1/core/persona" and service.name == "core":
                if self.command == "GET":
                    return self.send_json(200, service.personas.read_persona(query.get("role", ["presenter"])[0]))
                if self.command == "POST":
                    return self.send_json(200, service.personas.save_persona(json.loads(data)))
            if route.path == "/v1/core/compaction" and service.name == "core":
                if self.command == "GET":
                    return self.send_json(200, service.settings.read_compaction())
                if self.command == "POST":
                    return self.send_json(200, service.settings.save_compaction(json.loads(data)))
            if route.path == "/v1/core/env-settings" and service.name == "core":
                if self.command == "GET":
                    return self.send_json(200, {"values": service.env_settings.read()})
                if self.command == "POST":
                    return self.send_json(200, service.env_settings.save(json.loads(data)))
            if route.path == "/v1/core/backend-preference" and service.name == "core":
                if self.command == "GET":
                    directory = {name: service.registry.get_service(name)
                                 for name in ("tts", "asr", "llm")}
                    public = {name: {key: entry.get(key) for key in
                                     ("baseURL", "port", "healthPath") if entry.get(key) is not None}
                              for name, entry in directory.items()}
                    return self.send_json(200, {"ok": True, "config": service.backend_preference.read(),
                                                "directory": {"services": public}})
                if self.command == "POST":
                    return self.send_json(200, service.backend_preference.save(json.loads(data)))
            if route.path == "/v1/core/preset-file" and service.name == "core":
                if self.command == "GET":
                    return self.send_json(200, service.preset_file.read())
                if self.command == "POST":
                    return self.send_json(200, service.preset_file.save(json.loads(data)))
            if route.path == "/v1/core/service-directory" and service.name == "core" and self.command == "GET":
                keys = ("baseURL", "port", "healthPath", "management", "transport",
                        "apiKeyEnv", "apiKeyRef", "relayCapability", "mode",
                        "timeoutSeconds", "webURL", "weixinAdminURL")
                entries = {name: {key: row[key] for key in keys if key in row}
                           for name, row in service.registry.services().items()}
                return self.send_json(200, {"ok": True, "service": "core", "protocol": 1,
                                            "services": entries})
            if route.path == "/v1/core/tool-inventory" and service.name == "core" and self.command == "GET":
                return self.send_json(200, service.tool_inventory.read())
            if route.path == "/v1/core/terminal" and service.name == "core":
                kind = query.get("kind", [""])[0]
                key = query.get("id", [None])[0]
                body = json.loads(data) if self.command == "POST" else None
                return self.send_json(200, service.terminal_admin.request(self.command, kind, body, key))
            if route.path == "/v1/core/service-endpoints" and service.name == "core" and self.command == "POST":
                return self.send_json(200, service.registry.apply_discovered_endpoints(json.loads(data)))
            if self.command == "GET" and route.path in ("/health", "/v1/health"):
                return self.send_json(200, service.health())
            if self.command == "POST" and route.path == "/v1/shutdown":
                self.send_json(202, {"ok": True})
                threading.Thread(target=service.server.shutdown, daemon=True).start()
                return
            if route.path == "/v1/core":
                output = service.core_request(self.command, query.get("path", [""])[0],
                                              data if self.command == "POST" else None)
                return self.send_json(200, json.loads(output))
            self.send_json(404, {"error": "unknown route"})
        except BlockingIOError:
            self.send_json(429, {"error": "busy"})
        except (ValueError, TypeError, KeyError):
            self.send_json(400, {"error": "invalid request"})
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception:
            self.send_json(502, {"error": "upstream unavailable"})
