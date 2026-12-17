"""功能：为 Core 真实模型烟测提供隔离人格 HTTP 入口。
实现：只返回固定验收人格，不读取生产数据。
注册参数：port 默认为 18879。
"""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import sys


class PersonaHandler(BaseHTTPRequestHandler):
    """处理烟测需要的 Core persona 请求。"""

    def do_GET(self):
        """返回 presenter 人格或协议错误。"""
        if self.path == "/core/persona":
            body = json.dumps({"ok": True, "service": "core", "protocol": 1,
                               "text": "你是欣爱的隔离验收主人格。请准确处理用户任务。"}, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, *_args):
        """屏蔽测试服务器的非结构化访问日志。"""


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18879
    HTTPServer(("127.0.0.1", port), PersonaHandler).serve_forever()
