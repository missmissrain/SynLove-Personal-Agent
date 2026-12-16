"""功能：验证 TTS PCM 流读到首块后取消真实 HTTP 连接并可继续请求。
参数：无；测试上游为回环协议夹具，音频块为合成 PCM。
"""
import json
import socket
import threading
import time
from http.client import IncompleteRead
from http.server import BaseHTTPRequestHandler

import psutil
from kernel.transport.BoundedHttpServer import BoundedHttpServer
from kernel.transport.ServiceClient import ServiceClient


class TtsStreamWireAcceptance(BaseHTTPRequestHandler):
    """发送独立 PCM 块；首条流在发送首块后等待对端断开或 2 秒超时。"""

    def do_POST(self):
        """无参数；验证真实客户端参数并发回带采样率的分块音频。"""
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert data.get("stream") is True and data["response_format"] == "pcm"
        self.protocol_version = "HTTP/1.1"
        self.send_response(200)
        self.send_header("Content-Type", "audio/pcm")
        self.send_header("X-Sample-Rate", "24000")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self.wfile.write(b"4\r\n\x01\x00\x02\x00\r\n")
        self.wfile.flush()
        if data["input"] == "cancel":
            self.connection.settimeout(2)
            try:
                self.server.peer_closed = self.connection.recv(1) == b""
            except (socket.timeout,OSError):
                self.server.peer_closed = False
            self.server.peer_observed.set()
        elif data["input"] != "truncated":
            self.wfile.write(b"4\r\n\x03\x00\x04\x00\r\n0\r\n\r\n")
            self.wfile.flush()

    @classmethod
    def run(cls):
        """无参数；在回环真 HTTP 口验证取消速度，随后验证完整接收。"""
        with BoundedHttpServer(("127.0.0.1",0), cls) as server:
            server.peer_observed = threading.Event()
            worker = threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                client = ServiceClient({"baseURL":f"http://127.0.0.1:{server.server_port}/v1",
                    "timeoutSeconds":4,"model":"fixture","dialect":"breeze"})
                cancelled = threading.Event()
                first = threading.Event()
                cancel_times = []
                answers = []
                proc = psutil.Process()
                cpu = time.process_time()
                begin = time.monotonic()

                def chunks(value):
                    """value 为已收到的 PCM；只在首块抵达后允许发出取消。"""
                    assert value != b""
                    first.set()

                def synthesize():
                    """无参数；执行真实 TTS 流式调用，保存经过公共客户端的回执。"""
                    answers.append(client.synthesize_stream("cancel",on_chunk=chunks,cancel_event=cancelled))
                    cancel_times.append(time.monotonic())

                request = threading.Thread(target=synthesize)
                request.start()
                assert first.wait(3)
                time.sleep(.05)
                armed = time.monotonic()
                cancelled.set()
                request.join(5)
                assert answers and cancel_times and server.peer_observed.wait(3)
                reply = dict(answers[0])
                reply["firstChunk"] = reply["firstChunk"].hex()
                print(json.dumps({"phase":"cancel","input":{"firstChunkReceived":True},"receipt":reply,
                    "peerClosed":server.peer_closed,"cancelMs":round((cancel_times[0]-armed)*1000),
                    "firstChunkMs":round((armed-begin-.05)*1000),"cpuMs":round((time.process_time()-cpu)*1000),
                    "rssBytes":proc.memory_info().rss}),flush=True)
                began = time.monotonic()
                retry = client.synthesize_stream("resume")
                retry["firstChunk"] = retry["firstChunk"].hex()
                print(json.dumps({"phase":"retry","input":{"stream":True},"receipt":retry,
                     "ms":round((time.monotonic()-began)*1000),"rssBytes":proc.memory_info().rss}),flush=True)
                assert reply["cancelled"] and reply["bytes"] == 4
                assert server.peer_closed and cancel_times[0]-armed < 1
                assert retry["bytes"]==8 and not retry["cancelled"]
                begin = time.monotonic()
                try:
                    client.synthesize_stream("truncated")
                except IncompleteRead as error:
                    print(json.dumps({"phase":"truncated","input":{"terminator":False},
                        "receipt":{"errorClass":type(error).__name__},
                        "ms":round((time.monotonic()-begin)*1000)}),flush=True)
                else:
                    raise AssertionError("流缺少结束块却被作为完整音频接受")
            finally:
                server.shutdown()
                worker.join(5)


if __name__=="__main__":
    TtsStreamWireAcceptance.run()
