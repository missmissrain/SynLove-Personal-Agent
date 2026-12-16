"""功能：验收 QQ 平台 WebSocket 的文本入站、失败续传、去重和 Core 消费确认。
实现：真实 Channels 子进程及 Facts HTTP，使用本机 QQ 协议夹具和独占仓储。
注册参数：--expect-failure 验证修复前的 Facts 回执异常。
"""
import argparse
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import time
import uuid
from unittest.mock import patch

import psutil
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve

from QqLoopbackHttp import QqLoopbackHttp
from channels.QqCredentials import QqCredentials
from channels.connectors.ConnectorProcess import ConnectorProcess
from facts.FactsService import FactsService
from facts.qq.QqChannelFact import QqChannelFact
from facts.qq.QqRepository import QqRepository
from kernel.transport.HttpJson import JsonHttpClient


class QqIngressAcceptance:
    """提交固定平台消息，核验 QQ 确认序号和持久消费。"""

    def __init__(self):
        """无参数；初始化单次测试状态。"""
        self.message = {"op": 0, "s": 2, "t": "C2C_MESSAGE_CREATE",
            "d": {"id": "qq-fixture-message", "author": {"user_openid": "qq-fixture-user"},
                  "content": "隔离 QQ 文字入站验收"}}
        self.resumes = []
        self.heartbeats = []
        self.attempts = []
        self.first_failed = threading.Event()
        self.accepted = threading.Event()
        self.allow_replay = threading.Event()
        self.started = time.monotonic()
        self.cpu = time.process_time()

    def bridge(self, socket):
        """socket 为本轮平台连接；发送原消息并用相同序号测试重放。"""
        try:
            socket.send(json.dumps({"op": 10, "d": {"heartbeat_interval": 1000}}))
            identify = json.loads(socket.recv(timeout=6))
            active = identify["op"] == 2
            if not active:
                self.resumes.append(identify["d"]["seq"])
            self.record("handshake", {"op": identify["op"], "seq": identify["d"].get("seq")})
            if not active and not self.allow_replay.wait(8):
                return
            socket.send(json.dumps({"op": 0, "s": 1, "t": "READY" if active else "RESUMED",
                                    "d": {"session_id": "qq-fixture-session"}}))
            self.record("frame", self.message)
            socket.send(json.dumps(self.message))
            if not active:
                socket.send(json.dumps(self.message))
            while True:
                frame = json.loads(socket.recv(timeout=8))
                if frame["op"] == 1:
                    self.heartbeats.append(frame["d"])
                    socket.send('{"op":11}')
                    if frame["d"] == 2:
                        self.accepted.set()
        except (ConnectionClosed, TimeoutError):
            return

    def record(self, phase, receipt, request=None):
        """phase/receipt/request 为测试阶段、原回执及请求元数据。"""
        print(json.dumps({"phase": phase, "target": "QQ 回环平台 → Channels → Facts",
            "input": request, "receipt": receipt, "ms": round((time.monotonic()-self.started)*1000),
            "driverCpuMs": round((time.process_time()-self.cpu)*1000), "rssBytes": psutil.Process().memory_info().rss},
            ensure_ascii=False), flush=True)

    def run(self, expect_failure):
        """expect_failure 验证首个正常写入得到误报 503 的旧行为。"""
        with ExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="QqIngress-")))
            websockets = stack.enter_context(serve(self.bridge, "127.0.0.1", 0))
            platform = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), QqLoopbackHttp))
            platform.gateway = "ws://127.0.0.1:%d" % websockets.socket.getsockname()[1]
            repository = QqRepository(root / "qq.sqlite")
            facts = FactsService(root, port=0, channel_facts={"qq": QqChannelFact(root, repository)})
            original = repository.ingress.accept

            def accept(args):
                """args 是平台事件；只在修复后用独占夹具制造一次真正的写前失败。"""
                self.attempts.append(args)
                if len(self.attempts) == 1 and not expect_failure:
                    self.record("injected-storage-error", {"error": "OSError"}, args)
                    self.first_failed.set()
                    raise OSError("isolated acceptance outage before commit")
                value = original(args)
                self.record("repository-receipt", value, args)
                self.first_failed.set()
                return value

            stack.enter_context(patch.object(repository.ingress, "accept", side_effect=accept))
            self.start(stack, websockets)
            self.start(stack, platform)
            facts_worker = threading.Thread(target=facts.serve_forever, daemon=True)
            facts_worker.start()
            deadline = time.monotonic()+5
            while facts.server is None and facts_worker.is_alive() and time.monotonic() < deadline:
                time.sleep(.01)
            assert facts.server
            stack.callback(facts_worker.join, 5)
            stack.callback(facts.server.shutdown)
            facts_url = f"http://127.0.0.1:{facts.server.server_port}"
            config = root / "config"
            config.mkdir()
            catalog = config / "ServiceConfig.json"
            catalog.write_text(json.dumps({"version": 1, "services": {
                "channels": {"qqApiBaseURL": f"http://127.0.0.1:{platform.server_port}"},
                "facts": {"baseURL": facts_url+"/v1", "management": "external"}}}), encoding="utf-8")
            stack.enter_context(patch.dict(os.environ, {"SYNLOVE_SERVICE_CONFIG": str(catalog),
                "SYNLOVE_MODEL_CONFIG_DIR": str(config), "DSH_HOME": str(root / "Home")}))
            QqCredentials(root).save({"appId": "fixture", "clientSecret": "isolated-client"})
            actor = ConnectorProcess.for_root(root)
            stack.callback(actor.close)
            actor.start_runtime()
            assert self.first_failed.wait(10), "没有收到 WebSocket 文本事件"
            request = "/v1/facts/channels/qq/events?account=fixture"
            status, raw = JsonHttpClient(facts_url).request_response("GET", request, accept_errors=True)
            state = json.loads(raw)
            self.record("facts-pending-before-retry", {"http": status, "value": state}, request)
            if expect_failure:
                assert status == 503 and not state["ok"] and len(self.attempts) == 1
                assert not self.accepted.is_set()
                return
            assert status == 200 and state["value"]["events"] == []
            self.allow_replay.set()
            assert self.accepted.wait(10), "WebSocket 未确认重放序号"
            assert self.resumes == [1] and 2 in self.heartbeats
            reply = actor.call("qq.poll", {}, uuid.uuid4().hex, timeout=8)
            self.record("poll", reply)
            rows = reply["value"]["events"]
            assert len(rows) == 1 and rows[0]["event"] == {"t":self.message["t"],"d":self.message["d"]}
            ident = rows[0]["id"]
            for _ in range(2):
                ack = actor.call("qq.ack", {"id": ident}, uuid.uuid4().hex, timeout=8)
                self.record("core-ack", ack, {"id": ident})
                assert ack["value"]["acknowledged"]
            state = JsonHttpClient(facts_url).request_json("GET", request)
            self.record("facts-after-ack", state, request)
            proc = psutil.Process(actor.process.pid)
            self.record("sequence-confirmed", {"resumes": self.resumes, "heartbeatSequences": self.heartbeats,
                "attempts": len(self.attempts), "connectorPid": proc.pid, "connectorRssBytes":proc.memory_info().rss})
            assert state["value"]["events"] == [] and len(self.attempts) == 3

    @staticmethod
    def start(stack, server):
        """stack/server 为独占回环监听器及其资源栈。"""
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        stack.callback(thread.join, 5)
        stack.callback(server.shutdown)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--expect-failure", action="store_true")
    QqIngressAcceptance().run(parser.parse_args().expect_failure)
