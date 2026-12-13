"""服务器本机管理HTTP：统一端口17864；仅健康身份无需凭据，其余接口均需Bearer认证。

注册参数server.manager、server.token、server.artifacts；请求最大64KiB，不开放跨域，也不返回私钥。
"""
import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler
from kernel.terminal.DeviceProfile import DeviceProfile
from kernel.media.QrImage import QrImage
from kernel.transport.HttpRejection import HttpRejection
from terminalService.fleetService.DeviceFactsUnavailable import DeviceFactsUnavailable


class TerminalAdminHandler(BaseHTTPRequestHandler):
    """仅接受本机管理客户端，远端设备通信统一经过VPS中转。"""

    def do_GET(self):
        """无参数；读取设备列表、服务健康或指定已提交命令结果。"""
        self.handle_request("GET")

    def do_POST(self):
        """无参数；配对、设备更新、指令入队与本机产物服务动作。"""
        self.handle_request("POST")

    def handle_request(self, method):
        """method为HTTP方法；认证后进行有限路由，错误只回传脱敏类型。"""
        if self.path == "/health" and method == "GET":
            self.send_json(200, {"ok": True, "service": "terminal", "protocol": 1,
                                 "owner": getattr(self.server, "owner", "legacy")})
            return
        if not hmac.compare_digest(self.headers.get("Authorization","").encode(),
                                   ("Bearer "+self.server.token).encode()):
            HttpRejection.send(self, self.send_json, 401, {"ok":False,"error":"未授权"})
            return
        stopped = getattr(self.server, "stop_event", None)
        if method == "POST" and stopped is not None and stopped.is_set():
            HttpRejection.send(self, self.send_json, 503, {"ok":False,"error":"终端服务正在停止","code":"service_stopping"})
            return
        try:
            body={}
            if method=="POST":
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<=65536:
                    raise ValueError("请求大小无效")
                body=json.loads(self.rfile.read(size))
                if not isinstance(body,dict):
                    raise ValueError("请求必须为对象")
            manager=self.server.manager
            if self.path=="/v1/devices" and method=="GET":
                result={"ok":True,"devices":manager.registry.list()}
            elif self.path=="/v1/device-observations" and method=="GET":
                result={"ok":True,**manager.registry.observations()}
            elif self.path=="/v1/deviceTypes" and method=="GET":
                result={"ok":True,**DeviceProfile.describe_types()}
            elif self.path.startswith("/v1/device-identity/") and method=="GET":
                ident=self.path.rsplit("/",1)[-1]
                result={"ok":True,"device":manager.store.get_device_identity(ident)}
            elif self.path=="/v1/health" and method=="GET":
                outbound=getattr(self.server,"outbound",None)
                result={"ok":True,"protocol":"synlove-terminal-v1","pid":os.getpid(),
                        "owner":getattr(self.server,"owner","legacy"),
                        "hostDeviceId":str(manager.config.get("hostDeviceId") or "server"),
                        "relayConnected":self.server.node.connected,
                        "outboundNodeRunning":outbound.status()["running"] if outbound else None,
                        "notificationsConfigured":manager.notification_publisher is not None,
                        "relayError":getattr(self.server.node,"last_error","")}
            elif self.path=="/v1/shutdown" and method=="POST":
                if getattr(self.server,"owner",None)!="terminalService" or self.client_address[0] not in ("127.0.0.1","::1"):
                    self.send_json(403,{"ok":False,"error":"终端服务关闭请求被拒绝"})
                    return
                if body:
                    raise ValueError("终端服务关闭请求不得携带参数")
                result={"ok":True,"service":"terminal","protocol":1}
                threading.Thread(target=self.server.stop_event.set,daemon=True).start()
            elif self.path=="/v1/pair" and method=="POST":
                bundle=manager.pairing_bundle(body)
                result={"ok":True,"bundle":bundle}
                if bundle.get("kind")=="android" and bundle.get("transport")=="direct":
                    content=json.dumps(bundle,ensure_ascii=False,separators=(",",":"))
                    result["qrImage"]=QrImage.render(content,border=4,scale=6)
                    result["expiresSeconds"]=600
            elif self.path=="/v1/device/reserve" and method=="POST":
                device=manager.store.reserve_device(body)
                result={"ok":True,"device":device}
            elif self.path.startswith("/v1/instance/") and method=="GET":
                result={"ok":True,**manager.store.instance_state(self.path.split("/")[-1])}
            elif self.path=="/v1/instance/release" and method=="POST":
                manager.store.release_instance(body["id"],body["bootId"])
                result={"ok":True}
            elif self.path=="/v1/device" and method=="POST":
                manager.store.update_device(body["id"],body)
                result={"ok":True}
            elif self.path=="/v1/commands" and method=="POST":
                result={"ok":True,"id":manager.queue_command(body["deviceId"],body["command"])}
            elif self.path=="/v1/artifacts" and method=="POST":
                self.connection.settimeout(86400)
                result=self.server.artifacts.handle(body)
            elif self.path=="/v1/audio/route" and method in ("GET", "POST"):
                result=manager.audio_routes.request_route(body if method=="POST" else {"action":"status"})
            elif self.path.startswith("/v1/commands/") and method=="GET":
                result={"ok":True,**manager.store.command_result(self.path.split("/")[-1])}
            else:
                self.send_json(404,{"ok":False,"error":"接口不存在"})
                return
            self.send_json(200,result)
        except DeviceFactsUnavailable:
            self.send_json(503,{"ok":False,"error":"终端在线事实暂不可用","code":"facts_unavailable"})
        except Exception as exc:
            self.send_json(400,{"ok":False,"error":"终端请求失败："+type(exc).__name__,"detail-exc":str(exc)[:300]})

    def send_json(self,status,data):
        """status/data为响应；JSON UTF8且禁止缓存。"""
        raw=json.dumps(data,ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Cache-Control","no-store")
        self.end_headers()
        self.wfile.write(raw)

    def setup(self):
        """无参数；设置请求读取期限，限制慢连接占用管理线程。"""
        super().setup()
        self.connection.settimeout(8)

    def log_message(self,fmt,*args):
        """fmt/args为默认HTTP日志；不记录含接入码或个人路径的请求。"""
        return
