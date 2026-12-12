"""功能：验证微信扫码协议统一由 Channels 执行。
实现：回环 iLink 桩检查身份、二维码、重定向、确认保存及令牌不外泄。
注册参数：测试临时模型配置目录；不接触真实微信凭据。
"""
import json
import base64
import os
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from channels.WeixinQrLogin import WeixinQrLogin
from channels.GatewayService import GatewayService
from channels.WeixinCredentials import WeixinCredentials


class WeixinLoginTests(unittest.TestCase):
    """微信扫码请求和凭据持久化的真实 HTTP 回归。"""

    def setUp(self):
        """无参数；创建临时配置和回环 iLink 桩。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = self.root / "models" / "config"
        self.config.mkdir(parents=True)
        self.calls = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            """提供可观察的 iLink 请求响应。"""

            def log_message(self, *_args):
                """无参数；静默测试访问日志。"""

            def _reply(self, data):
                """data 为响应对象；返回 JSON。"""
                raw = json.dumps(data).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                """无参数；记录身份和原有 token，返回扫码票据。"""
                length = int(self.headers.get("Content-Length", "0"))
                owner.calls.append((self.command, self.path, dict(self.headers),
                                    json.loads(self.rfile.read(length))))
                self._reply({"qrcode": "ticket", "qrcode_img_content": "https://qr.example/test"})

            def do_GET(self):
                """无参数；确认扫码并返回仅用于内部保存的凭据。"""
                owner.calls.append((self.command, self.path, dict(self.headers), None))
                self._reply({"status": "confirmed", "bot_token": "new-secret",
                             "ilink_bot_id": "new-bot", "ilink_user_id": "user"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        (self.config / "modelConfig.json").write_text(
            json.dumps({"weixin": {"baseURL": self.base}, "other": 1}), encoding="utf-8")
        (self.config / "secrets.json").write_text(
            json.dumps({"weixin": {"token": "old-secret"}, "other": 2}), encoding="utf-8")
        private = WeixinCredentials(self.root)
        private.config_path.parent.mkdir(parents=True, exist_ok=True)
        private.config_path.write_text(json.dumps({"weixin": {"baseURL": self.base,
            "botId": "old-bot"}}), encoding="utf-8")
        private.secret_path.write_text(json.dumps({"weixin": {"token": "old-secret"}}), encoding="utf-8")
        (self.config / "serviceConfig.json").write_text(
            json.dumps({"version": 1, "services": {"facts": {"baseURL": "http://127.0.0.1:18802/v1"},
                                                      "channels": {"baseURL": "http://127.0.0.1:18805/v1"}}}),
            encoding="utf-8")
        self.env = patch.dict(os.environ, {"SYNLOVE_MODEL_CONFIG_DIR": str(self.config),
                                        "DSH_HOME": str(self.root / "runtime"),
                                        "WEIXIN_ILINK_APP_ID": "fixture-app",
                                        "WEIXIN_ILINK_APP_VERSION": "fixture-version"})
        self.env.start()

    def tearDown(self):
        """无参数；释放回环服务器与临时文件。"""
        self.env.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.temp.cleanup()

    def test_begin_and_confirm_saves_only_in_channels(self):
        """确认后只将 token 写入密钥文件，公开结果不含 token。"""
        login = WeixinQrLogin(self.root)
        with patch.object(login.credentials, "local_tokens", return_value=["old-secret"]):
            qr = login.begin(with_image=False)
        self.assertEqual(qr["qrcode"], "ticket")
        self.assertEqual(self.calls[0][3], {"local_token_list": ["old-secret"]})
        self.assertEqual(self.calls[0][2]["Ilink-App-Id"], "fixture-app")
        self.assertEqual(self.calls[0][2]["Ilink-App-Clientversion"], "fixture-version")
        result = login.poll("ticket", verify_code="1&2")
        self.assertEqual(result["status"], "confirmed")
        self.assertNotIn("new-secret", json.dumps(result))
        self.assertIn("verify_code=1%262", self.calls[1][1])
        store = WeixinCredentials(self.root)
        config = json.loads(store.config_path.read_text(encoding="utf-8"))
        secrets = json.loads(store.secret_path.read_text(encoding="utf-8"))
        self.assertEqual(config["weixin"]["botId"], "new-bot")
        self.assertNotIn("token", config["weixin"])
        self.assertEqual(json.loads((self.config / "modelConfig.json").read_text(encoding="utf-8"))["other"], 1)
        self.assertEqual(secrets["weixin"]["token"], "new-secret")
        self.assertEqual(json.loads((self.config / "secrets.json").read_text(encoding="utf-8"))["other"], 2)

    def test_no_write_does_not_change_credentials(self):
        """save=False 为 CLI 预览模式；确认后原文件字节不变。"""
        store = WeixinCredentials(self.root)
        before = [path.read_bytes() for path in (store.config_path, store.secret_path)]
        login = WeixinQrLogin(self.root)
        with patch.object(login.credentials, "local_tokens", return_value=["old-secret"]):
            login.begin(with_image=False)
        self.assertEqual(login.poll("ticket", save=False)["status"], "confirmed")
        after = [path.read_bytes() for path in (store.config_path, store.secret_path)]
        self.assertEqual(before, after)

    def test_gateway_http_does_not_expose_token(self):
        """真实 Channels HTTP 二维码与状态接口只返回可公开字段。"""
        gateway = GatewayService(self.root, port=0)
        gateway.weixin_login = WeixinQrLogin(self.root)
        with patch.object(gateway.weixin_login.credentials, "local_tokens", return_value=["old-secret"]):
            gateway.start()
            try:
                for _ in range(100):
                    if gateway.server is not None:
                        break
                    time.sleep(0.01)
                base = "http://127.0.0.1:%d" % gateway.server.server_address[1]
                request = urllib.request.Request(base + "/v1/weixin/qr", b"{}",
                                                 {"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(request, timeout=5) as response:
                    qr = json.load(response)
                self.assertEqual(qr["qrcode"], "ticket")
                png = base64.b64decode(qr["image"].split(",", 1)[1])
                self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
                with urllib.request.urlopen(base + "/v1/weixin/qr/status?qrcode=ticket", timeout=5) as response:
                    status = json.load(response)
                self.assertEqual(status["status"], "confirmed")
                self.assertNotIn("new-secret", json.dumps(status))
            finally:
                if gateway.server is not None:
                    gateway.server.shutdown()
                    gateway.server.server_close()

    def test_second_file_failure_restores_original_credentials(self):
        """密钥写入失败时恢复配置与密钥，失效标记保持原状。"""
        writer = WeixinCredentials(self.root)
        before = [path.read_bytes() for path in (writer.config_path, writer.secret_path)]
        flag = self.root / "runtime" / "weixin-token-invalid.flag"
        flag.parent.mkdir()
        flag.write_text("invalid", encoding="utf-8")
        from kernel.storage.AtomicJson import AtomicJson
        real_write = AtomicJson.write

        def fail_secrets(path, value):
            """path/value 为写入参数；只拒绝密钥文件的第一次写入。"""
            if Path(path).name == "WeixinSecrets.json":
                raise OSError("fixture write failure")
            return real_write(path, value)

        with patch.object(AtomicJson, "write", side_effect=fail_secrets):
            with self.assertRaises(OSError):
                writer.save("new-secret", "new-bot")
        after = [path.read_bytes() for path in (writer.config_path, writer.secret_path)]
        self.assertEqual([json.loads(raw) for raw in before], [json.loads(raw) for raw in after])
        self.assertTrue(flag.is_file())


if __name__ == "__main__":
    unittest.main()
