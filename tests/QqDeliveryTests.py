"""功能：验证 QQ 调用方到通道服务的本机 HTTP 闭环。
实现：随机回环端口、临时目录和假 QQ 接口。参数：无，不调用外部平台。
"""

import json
import base64
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from channels.GatewayService import GatewayService
from channels.QqDeliveryClient import QqDeliveryClient
from channels.QqSender import QqSender
from kernel.transport.HttpJson import JsonHttpClient
from QqProtocolFixture import QqProtocolFixture
import time


class QqDeliveryTests(unittest.TestCase):
    """验证原有召回行为、入站隔离和统一回执。"""

    @classmethod
    def setUpClass(cls):
        """建立隔离服务目录，让临时项目根不回退读取生产配置。"""
        cls._config_dir = Path(tempfile.mkdtemp(prefix="synlove-qq-catalog-"))
        (cls._config_dir / "modelConfig.json").write_text("{}", encoding="utf-8")
        (cls._config_dir / "serviceConfig.json").write_text(json.dumps({"version": 1, "services": {
            "facts": {"baseURL": "http://127.0.0.1:1/v1", "management": "external", "timeoutSeconds": 3},
            "channels": {"baseURL": "http://127.0.0.1:18805/v1", "management": "external",
                         "qqApiBaseURL": "http://127.0.0.1:1",
                         "voiceBaseURL": "http://127.0.0.1:18812", "weixinAdminURL": "http://127.0.0.1:18801",
                         "qqAdminURL": "http://127.0.0.1:18803", "terminalAdminURL": "http://127.0.0.1:18864"},
            "llm": {"baseURL": "http://127.0.0.1:18800/v1", "management": "external", "model": "fixture", "timeoutSeconds": 30},
            "tts": {"baseURL": "http://127.0.0.1:18806/v1", "management": "external", "model": "fixture", "timeoutSeconds": 30},
            "asr": {"baseURL": "http://127.0.0.1:18807/v1", "management": "external", "model": "fixture", "timeoutSeconds": 30},
        }}), encoding="utf-8")
        cls._previous_catalog = os.environ.get("SYNLOVE_SERVICE_CONFIG")
        os.environ["SYNLOVE_SERVICE_CONFIG"] = str(cls._config_dir / "serviceConfig.json")

    @classmethod
    def tearDownClass(cls):
        """恢复外部环境并删除隔离目录。"""
        if cls._previous_catalog is None:
            os.environ.pop("SYNLOVE_SERVICE_CONFIG", None)
        else:
            os.environ["SYNLOVE_SERVICE_CONFIG"] = cls._previous_catalog
        shutil.rmtree(cls._config_dir, ignore_errors=True)

    def test_http_relay_and_wakeup(self):
        """无参数；真网关接收两种策略，假 QQ 拒绝直发后按授权召回。"""
        with QqProtocolFixture([(403, {"code": 40034100}), (200, {"id": "fake-id"}),
                                (403, {"code": 40034100})]) as fixture:
            gateway = GatewayService(fixture.root, port=0, senders={"qq": QqSender(root=fixture.root)}).start()
            deadline = time.monotonic() + 5
            while gateway.server is None and time.monotonic() < deadline: time.sleep(.01)
            self.assertIsNotNone(gateway.server)
            base = "http://127.0.0.1:%d" % gateway.server.server_port
            try:
                with patch.dict(os.environ, {"SYNLOVE_MESSAGE_URL": base}):
                    result = QqDeliveryClient("fake-user").push("测试")
                    self.assertEqual((result["state"], result["mode"], result["id"]),
                                     ("delivered", "wakeup", "fake-id"))
                    self.assertFalse(QqDeliveryClient("fake-user", False).push("测试")["ok"])
                sends = [row[1] for row in fixture.requests if row[0].endswith("/messages")]
                self.assertEqual(len(sends), 3)
                self.assertTrue(sends[1]["is_wakeup"])
            finally:
                gateway.server.shutdown()
                gateway.server.server_close()

    def test_bot_identity_uses_channel_http_and_filters_credentials(self):
        """真实回环查询只返回官方身份字段，并拒绝浏览器跨源访问。"""
        with QqProtocolFixture() as fixture:
            gateway = GatewayService(fixture.root, port=0).start()
            deadline = time.monotonic() + 5
            while gateway.server is None and time.monotonic() < deadline: time.sleep(.01)
            self.assertIsNotNone(gateway.server)
            client = JsonHttpClient("http://127.0.0.1:%d" % gateway.server.server_port)
            try:
                path = "/v1/qq/bot"
                status, _ = client.request_response("GET", path, headers={"Origin": "https://example.test"}, accept_errors=True)
                self.assertEqual(status, 403)
                result = client.request_json("GET", path)
                self.assertEqual(result["bot"], {"id": "bot", "username": "测试", "share_url": "https://example.test/bot"})
                qr_path = "/v1/qq/qr"
                status, _ = client.request_response("GET", qr_path,
                    headers={"Origin": "https://example.test"}, accept_errors=True)
                self.assertEqual(status, 403)
                qr = client.request_json("GET", qr_path)
                self.assertEqual(qr["bot"], result["bot"])
                self.assertTrue(base64.b64decode(qr["png"].split(",", 1)[1]).startswith(b"\x89PNG\r\n\x1a\n"))
                self.assertNotIn("secret", json.dumps(qr))
                self.assertEqual(sum(row[0].endswith("/getAppAccessToken") for row in fixture.requests), 1)
                with patch("channels.OfficialQqSender.OfficialQqSender.bot_status",
                           return_value={"bot": {"share_url": "https://example.test/bot"}}), \
                     patch("channels.GatewayService.QrImage.render", side_effect=ImportError):
                    status, _ = client.request_response("GET", qr_path, accept_errors=True)
                self.assertEqual(status, 503)
            finally:
                gateway.server.shutdown()
                gateway.server.server_close()

    def test_save_credentials_via_gateway_preserves_old_settings(self):
        """随机端口验证旧配置兼容、HTTP 更新和独立文件原子写入。"""
        from channels.QqCredentials import QqCredentials
        import time
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"SYNLOVE_MODEL_CONFIG_DIR": folder}):
            root = Path(folder)
            store = QqCredentials(root)
            legacy = root / "config/secrets.json"
            legacy.parent.mkdir()
            original = json.dumps({"qq": {"appId": "old", "clientSecret": "old"}, "weixin": {"token": "fixture"}})
            legacy.write_text(original, encoding="utf-8")
            self.assertEqual(store.read(), {})
            gateway = GatewayService(root, port=0).start()
            deadline = time.monotonic() + 3
            while gateway.server is None and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertIsNotNone(gateway.server)
            try:
                client = JsonHttpClient(f"http://127.0.0.1:{gateway.server.server_port}")
                body = {"appId": " new ", "clientSecret": " fixture "}
                path = "/v1/qq/bot"
                status, _ = client.request_response("POST", path, json.dumps(body).encode(),
                    headers={"Origin": "https://example.test"}, accept_errors=True)
                self.assertEqual(status, 403)
                self.assertFalse(store.path.exists())
                result = client.request_json("POST", path, body)
                self.assertEqual(set(result), {"ok", "note"})
                self.assertEqual(store.read(), {"appId": "new", "clientSecret": "fixture"})
                self.assertEqual(legacy.read_text(encoding="utf-8"), original)
                with patch("kernel.storage.AtomicJson.os.replace", side_effect=PermissionError):
                    with self.assertRaises(PermissionError):
                        store.save({"appId": "second", "clientSecret": "fixture"})
                self.assertEqual(store.read(), {"appId": "new", "clientSecret": "fixture"})
                self.assertEqual(list(root.glob(".qqCredentials-*")), [])
            finally:
                gateway.server.shutdown()
                gateway.server.server_close()

    def test_default_delivery_endpoint_uses_service_catalog(self):
        """通过非默认目录端口构造统一出站路径。"""
        with patch.dict("os.environ", {"SYNLOVE_MESSAGE_URL": ""}), \
                patch("channels.QqDeliveryClient.ServiceCatalog") as catalog:
            catalog.return_value.get_service.return_value = {"baseURL": "http://localhost:18805/v1"}
            self.assertEqual(QqDeliveryClient("fixture").http.base, "http://localhost:18805")
            catalog.return_value.get_service.assert_called_once_with("channels")

    def test_queued_result_is_not_delivery(self):
        """无参数；意外得到排队回执时，调用方不更新已送达状态。"""
        with patch.object(JsonHttpClient, "request_json", return_value={
            "ok": True, "dispatch": {"ok": True, "state": "queued", "id": "queued-id"},
        }):
            self.assertFalse(QqDeliveryClient("fake-user").push("测试")["ok"])

    def test_inbound_cannot_select_official_delivery(self):
        """无参数；丢弃入站元数据中专供主动投递使用的字段。"""
        with tempfile.TemporaryDirectory() as root:
            meta_seen = {}

            def sender(envelope, text):
                """envelope 为网关生成的信封；记录通道看到的元数据。"""
                meta_seen.update(envelope.meta)
                return {"ok": True}

            gateway = GatewayService(root, port=0, senders={"qq": sender}, agent=lambda _: "测试").gateway
            gateway.handle_inbound({"channel": "qq", "text": "测试", "meta": {
                "officialQq": True, "allowWakeupFallback": True, "msgId": "reply-id",
            }})
            self.assertEqual(meta_seen, {"msgId": "reply-id"})
