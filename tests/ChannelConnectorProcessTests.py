"""功能：验证Channels真实Node管道、平台HTTP、凭据更新及逐请求取消。
实现：临时私有配置与随机本机上游，不连接微信、QQ或真实Core，不播放或发真实消息。
注册参数：使用PATH中的Node>=24；本批仅编写，统一验收阶段执行。
"""
import json
import os
import tempfile
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from channels.ChannelBootstrap import ChannelBootstrap
from channels.connectors.ConnectorProcess import ConnectorProcess


class ChannelConnectorProcessTests(unittest.TestCase):
    """通过真实子进程和网络核对所属服务保管凭据，不以mock替代协议执行。"""

    def setUp(self):
        """无参数；构造唯一临时配置、可阻塞上游及所属进程。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.entered, self.release = threading.Event(), threading.Event()
        self.records = []
        records, entered, release = self.records, self.entered, self.release

        class Upstream(BaseHTTPRequestHandler):
            """假平台仅监听本机随机端口，固定返回协议JSON或媒体字节。"""
            def do_POST(self):
                """无参数；保存实际请求头，在指定游标上等待取消测试。"""
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                records.append({"path": self.path, "headers": dict(self.headers), "body": body})
                if body.get("get_updates_buf") == "blocked":
                    entered.set()
                    release.wait(8)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                try:
                    self.wfile.write(b'{"ret":0,"msgs":[],"get_updates_buf":"next"}')
                except OSError:
                    pass

            def do_GET(self):
                """无参数；返回会话附件原始字节，不生成外部资源。"""
                self.send_response(200)
                self.send_header("Content-Length", "7")
                self.end_headers()
                self.wfile.write(b"fixture")

            def log_message(self, *_args):
                """_args为访问日志；测试不记录请求头或正文。"""
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.server.server_port
        folder = self.root / "config/channels"
        folder.mkdir(parents=True)
        (folder / "WeixinConfig.json").write_text(json.dumps({"weixin": {"baseURL": self.base}}), encoding="utf-8")
        self.write_key("fixture-private-one")
        self.env = patch.dict(os.environ, {"DSH_HOME": str(self.root / "runtime/dsh")})
        self.env.start()
        self.actor = ConnectorProcess(self.root)

    def write_key(self, value):
        """value为测试凭据；只写当前临时Channels配置。"""
        (self.root / "config/channels/WeixinSecrets.json").write_text(
            json.dumps({"weixin": {"token": value}}), encoding="utf-8")

    def tearDown(self):
        """无参数；取消请求，回收子进程和HTTP服务后删除临时目录。"""
        self.release.set()
        self.actor.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.env.stop()
        self.temp.cleanup()

    def test_real_protocol_and_metadata_never_return_platform_key(self):
        """真实Node完成平台请求；Core元数据只含账号指纹及代理相对路径。"""
        reply = self.actor.call("weixin.get_updates", {"cursor": "cursor"}, uuid.uuid4().hex, timeout=4)
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["value"]["get_updates_buf"], "next")
        self.assertEqual(self.records[0]["headers"]["Authorization"], "Bearer fixture-private-one")
        meta = ChannelBootstrap(self.root).snapshot()
        self.assertEqual(meta["weixin"]["baseURL"], "/v1/connectors")
        self.assertNotIn("fixture-private-one", json.dumps(meta))
        self.assertNotIn(self.base, json.dumps(meta))
        self.assertEqual(len(meta["weixin"]["token"]), 64)
        media = self.actor.call("weixin.download_media", {"full_url": self.base + "/media"}, uuid.uuid4().hex, timeout=4)
        self.assertEqual(media["value"]["dataBase64"], "Zml4dHVyZQ==")

    def test_credential_rotation_replaces_only_owned_process(self):
        """凭据改变时回收旧实例，新请求使用新凭据；不复用旧进程的迟到结果。"""
        self.actor.call("weixin.get_updates", {"cursor": "first"}, uuid.uuid4().hex, timeout=4)
        previous = self.actor.process
        self.write_key("fixture-private-two")
        reply = self.actor.call("weixin.get_updates", {"cursor": "second"}, uuid.uuid4().hex, timeout=4)
        self.assertTrue(reply["ok"])
        self.assertIsNotNone(previous.poll())
        self.assertNotEqual(self.actor.process.pid, previous.pid)
        self.assertEqual(self.records[-1]["headers"]["Authorization"], "Bearer fixture-private-two")

    def test_cancel_is_scoped_and_does_not_repeat_platform_request(self):
        """取消只中止指定长轮询，随后同一协议进程仍可处理新请求。"""
        key, replies = uuid.uuid4().hex, []

        def request():
            """无参数；运行唯一阻塞请求，把明确回执留给主测试线程。"""
            replies.append(self.actor.call("weixin.get_updates", {"cursor": "blocked"}, key, timeout=6))

        worker = threading.Thread(target=request)
        worker.start()
        try:
            self.assertTrue(self.entered.wait(5))
            self.actor.cancel(key)
            worker.join(4)
            self.assertFalse(worker.is_alive())
            self.assertEqual(replies[0]["errorType"], "AbortError")
            self.assertEqual(len(self.records), 1)
            self.release.set()
            self.assertTrue(self.actor.call("weixin.get_updates", {"cursor": "next"}, uuid.uuid4().hex, timeout=4)["ok"])
        finally:
            self.release.set()
            worker.join(8)

    def test_unknown_actions_cannot_start_process_or_invoke_shell(self):
        """任意方法名和非法请求号在父服务拒绝，不触发Node或平台请求。"""
        with self.assertRaises(ValueError):
            self.actor.call("shell.exec", {}, uuid.uuid4().hex)
        with self.assertRaises(ValueError):
            self.actor.call("weixin.get_updates", {}, "bad\nrequest")
        self.assertIsNone(self.actor.process)
        self.assertEqual(self.records, [])
