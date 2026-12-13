"""功能：QQ实际协议进程的隔离HTTP夹具，文本/媒体/身份共用同一令牌入口。
实现：仅随机回环地址；Facts主动回503，禁止平台网关启动，不连接QQ或用户服务。
注册参数：replies为消息接口响应顺序，root为可选临时服务根。
"""
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from channels.QqCredentials import QqCredentials
from channels.connectors.ConnectorProcess import ConnectorProcess


class QqProtocolFixture:
    """服务凭据、配置与子进程全部限于本次临时目录。"""

    def __init__(self, replies=None, root=None):
        """replies为有序发送响应；root为空时创建独占临时目录。"""
        self.replies = list(replies or [])
        self.temp = tempfile.TemporaryDirectory() if root is None else None
        self.root = Path(self.temp.name if self.temp else root)
        self.requests = []

    def __enter__(self):
        """无参数；启动假平台并覆盖显式登记，真实Node只能访问本次HTTP地址。"""
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            """协议夹具，拒绝所有Facts请求以阻止平台网关连接。"""

            def do_POST(self):
                """无参数；处理实际令牌、上传与消息JSON，Facts请求不计入平台记录。"""
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                if self.path.startswith("/facts/"):
                    return self.reply(503, {"ok": False})
                fixture.requests.append((self.path, body, dict(self.headers)))
                if self.path.endswith("/getAppAccessToken"):
                    self.reply(200, {"access_token": "fake-token", "expires_in": 7200})
                elif self.path.endswith("/files"):
                    self.reply(200, {"file_info": "fixture-media"})
                elif self.path.endswith("/messages"):
                    status, value = fixture.replies.pop(0) if fixture.replies else (200, {"id": "fixture-message"})
                    self.reply(status, value)
                else:
                    self.reply(404, {"ok": False})

            def do_GET(self):
                """无参数；只返回公开身份夹具，额外secret字段应被真实协议所有者滤除。"""
                if self.path.endswith("/gateway"):
                    return self.reply(503, {"ok": False})
                fixture.requests.append((self.path, None, dict(self.headers)))
                self.reply(200, {"id": "bot", "username": "测试", "share_url": "https://example.test/bot",
                                 "secret": "must-not-return"})

            def reply(self, status, value):
                """status/value为假平台响应，支持无效JSON测试；不输出HTTP访问日志。"""
                data = json.dumps(value).encode("utf-8") if isinstance(value, dict) else value
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_args):
                """_args为访问日志；测试不输出凭据或正文。"""
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_port
        folder = self.root / "config"
        folder.mkdir(parents=True, exist_ok=True)
        self.catalog = folder / "ProtocolFixtureServices.json"
        self.catalog.write_text(json.dumps({"version": 1, "services": {
            "channels": {"qqApiBaseURL": self.base, "apiKeyRef": "", "apiKeyEnv": ""},
            "facts": {"baseURL": self.base + "/facts", "management": "external", "apiKeyRef": "", "apiKeyEnv": ""}}}), encoding="utf-8")
        QqCredentials(self.root).save({"appId": "fixture", "clientSecret": "fixture-secret"})
        self.env = patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(self.catalog),
                              "SYNLOVE_MODEL_CONFIG_DIR": str(folder), "DSH_HOME": str(self.root / "home")})
        self.env.start()
        self.actor = ConnectorProcess.for_root(self.root)
        return self

    def __exit__(self, *_args):
        """_args为上下文退出信息；精确关闭所属子进程及HTTP，再恢复外部环境。"""
        try:
            self.actor.close()
        finally:
            try:
                self.server.shutdown()
                self.server.server_close()
                self.thread.join(3)
            finally:
                self.env.stop()
                if self.temp:
                    self.temp.cleanup()
