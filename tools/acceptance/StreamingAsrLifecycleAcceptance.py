"""功能：验证真实 Zipformer 多句、端侧取消及流式超时。参数为隔离目录、Models 仓和权重根。"""
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
import wave

import psutil
from websockets.sync.server import serve
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.transport.HttpJson import JsonHttpClient
from kernel.terminal.runtime.client.StreamingAsrClient import StreamingAsrClient
from services.StreamingAsrClient import StreamingAsrClient as ChannelsAsrClient


class StreamingAsrLifecycleAcceptance:
    """使用真实本地模型验证连续语音，受控 WebSocket 单独验证缺少握手和终态。"""

    def run(self, root, backend, model):
        """root 为新隔离目录，backend/model 为已安装的模型服务及 Zipformer 权重路径。"""
        root.mkdir()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            port = listener.getsockname()[1]
        manager = ProcessManager(root)
        child = manager.spawn(ProcessSpec("zipformer",[sys.executable,"-X","utf8",
            str(backend/"modelHub/RunStreamingAsr.py"),"--port",str(port)],cwd=root,
            env={**os.environ,"SYNLOVE_STREAMING_ASR_MODEL_DIR":str(model)}))
        try:
            api = JsonHttpClient(f"http://127.0.0.1:{port}",timeout=1)
            deadline = time.monotonic()+10
            while child.poll() is None and time.monotonic()<deadline:
                try:
                    if api.request_json("GET","/health")["ok"]:
                        break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError("Zipformer 未就绪")
            real = StreamingAsrClient(f"ws://127.0.0.1:{port}",timeout_seconds=8)
            proc = psutil.Process(child.pid)

            def read(name):
                """name 为模型公开自带 WAV 名；读取 16kHz PCM 和来源摘要。"""
                path = model/"test_wavs"/name
                with wave.open(str(path),"rb") as wav:
                    assert wav.getparams()[:3] == (1,2,16000)
                    return wav.readframes(wav.getnframes()), hashlib.sha256(path.read_bytes()).hexdigest()

            def transcribe(phase, pcm, hashes, client, interrupt=False):
                """phase/pcm/hashes 表示场景和来源；client 为实际连接，interrupt 注入本地录音取消。"""
                partial, final = [], []
                started, cpu = time.monotonic(), sum(proc.cpu_times()[:2])

                def frames():
                    """无参数；将 WAV 分块供真实客户端发送，取消场景在八帧后中止。"""
                    for idx in range(0,len(pcm),3200):
                        if interrupt and idx >= 25600:
                            raise InterruptedError("acceptance audio capture cancelled")
                        yield pcm[idx:idx+3200]

                try:
                    reply = client.transcribe(frames(),on_partial=partial.append,on_final=final.append)
                except (TimeoutError,RuntimeError,InterruptedError,OSError) as error:
                    reply = {"errorClass":type(error).__name__,"error":str(error)}
                print(json.dumps({"phase":phase,"target":"isolated ASR WebSocket",
                    "input":{"sha256":hashes,"pcmBytes":len(pcm)},"receipt":reply,
                    "partials":partial,"finals":final,"ms":round((time.monotonic()-started)*1000),
                    "modelCpuMs":round((sum(proc.cpu_times()[:2])-cpu)*1000),
                    "modelRssBytes":proc.memory_info().rss},ensure_ascii=False),flush=True)
                return reply, final

            left, left_sha = read("0.wav")
            right, right_sha = read("1.wav")
            gap = bytes(96000)
            single, _ = transcribe("single",left,[left_sha],real)
            joined, segments = transcribe("two-sentences",left+gap+right+gap,[left_sha,right_sha],real)
            aborted, _ = transcribe("cancelled-input",left,[left_sha],real,interrupt=True)
            next_turn, _ = transcribe("after-cancel",left,[left_sha],real)
            missing_ready, missing_final, boundary_only = self.faults(transcribe, left[:6400])
            expected = " ".join(row["text"] for row in segments if row["text"])
            result = {"phase":"assessment","segmentCount":len([row for row in segments if row["text"]]),
                "textMatchesAllSegments":bool(expected) and joined.get("text")==expected,
                "sameClientClass":StreamingAsrClient is ChannelsAsrClient,
                "cancelled":aborted.get("errorClass")=="InterruptedError",
                "nextTurnRecovered":bool(single.get("text")) and single.get("text")==next_turn.get("text"),
                "readyTimeout":missing_ready.get("errorClass")=="TimeoutError",
                "finalTimeout":missing_final.get("errorClass")=="TimeoutError",
                "boundaryIsNotCompletion":boundary_only.get("errorClass")=="TimeoutError"}
            print(json.dumps(result),flush=True)
            assert result["segmentCount"] >= 2
            assert all(value for key,value in result.items() if key not in ("phase","segmentCount"))
        finally:
            print(json.dumps({"phase":"cleanup","stopped":manager.stop("zipformer",tree=True)}),flush=True)

    def faults(self, transcribe, pcm):
        """transcribe 调用受控协议服务，pcm 为节选音频；模拟迟到握手和缺终态。"""
        mode = "ready"

        def handler(ws):
            """ws 为真实回环连接；在客户端结束前不伪造完整结果。"""
            if mode in ("final","boundary"):
                ws.send('{"ready":true}')
                for message in ws:
                    if isinstance(message,bytes):
                        ws.send('{"text":"partial","is_final":false}')
                    elif mode == "boundary" and json.loads(message).get("is_speaking") is False:
                        ws.send('{"text":"endpoint","is_final":true,"finalReason":"endpoint"}')
            else:
                for _ in ws:
                    pass

        with serve(handler,"127.0.0.1",0) as server:
            worker = threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            url = f"ws://127.0.0.1:{server.socket.getsockname()[1]}"
            try:
                ready,_=transcribe("missing-ready",pcm,[],StreamingAsrClient(url,timeout_seconds=.3))
                mode = "final"
                final,_=transcribe("missing-final",pcm,[],ChannelsAsrClient(url,timeout_seconds=.3))
                mode = "boundary"
                boundary,_ = transcribe("endpoint-without-completion",pcm,[],ChannelsAsrClient(url,timeout_seconds=.3))
                return ready,final,boundary
            finally:
                server.shutdown()
                worker.join(5)


if __name__ == "__main__":
    StreamingAsrLifecycleAcceptance().run(*(Path(value).resolve() for value in sys.argv[1:4]))
