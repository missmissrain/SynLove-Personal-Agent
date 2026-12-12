"""功能：探针跨 HTTP 回归的随机端口响应器。
实现：提供模型状态、404、重定向与访问计数；不访问真实设备或模型。
注册参数：server.rows 为模型状态，server.calls 为访问记录。
"""
import json
from http.server import BaseHTTPRequestHandler


class ProbeHttpFixture(BaseHTTPRequestHandler):
    """仅供本机探针回归的 HTTP 协议夹具。"""

    def do_GET(self):
        """无参数；记录路径后返回模型服务实际契约形状或重定向。"""
        self.server.calls.append((self.path, self.headers.get("Authorization")))
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", self.server.redirect)
            self.end_headers()
            return
        if self.path.endswith("/health"):
            status, value = 200, {"ok": True, "service": "modelhub", "protocol": 1}
        elif self.path.endswith("/v1/gpu/status"):
            status, value = self.server.status, {"ok": True, "models": self.server.rows}
        else:
            status, value = 404, {"error": "not found"}
        body = json.dumps(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        """format/args 为标准 HTTP 日志参数；测试不打印请求正文或凭据。"""
