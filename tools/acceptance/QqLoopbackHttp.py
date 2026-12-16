"""功能：为 QQ 入站验收提供本机平台发现与临时令牌接口。
注册参数：server.gateway 提供隔离的 WebSocket 地址，拒绝其他平台动作。
"""
from http.server import BaseHTTPRequestHandler
import json


class QqLoopbackHttp(BaseHTTPRequestHandler):
    """模拟 QQ 平台 HTTP 边界。"""

    def do_GET(self):
        """无参数；返回本轮 WebSocket 路径。"""
        if self.path != "/gateway":
            return self.reply(404, {})
        return self.reply(200, {"url": self.server.gateway})

    def do_POST(self):
        """无参数；只处理模拟令牌交换。"""
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.path != "/app/getAppAccessToken":
            return self.reply(404, {})
        return self.reply(200, {"access_token": "loopback-token", "expires_in": 7200})

    def reply(self, status, data):
        """status/data 为平台模拟 HTTP 响应。"""
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *_args):
        """_args 为访问日志参数。禁止在验收记录输出平台令牌。"""
