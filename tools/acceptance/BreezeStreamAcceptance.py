"""功能：以独立 Breeze 真权重实例验收 PCM 增量、取消释放和 WAV 兼容。
参数：隔离源码根、安装模型的只读目录。使用 INT8/FP32-depth，隔离预算为 3.45 GiB。
"""
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
import wave

import psutil
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.transport.HttpJson import JsonHttpClient
from kernel.transport.ServiceClient import ServiceClient


class BreezeStreamAcceptance:
    """真实生成时测首块延迟、连接取消和下一请求回执。"""

    def run(self, root, installed):
        """root 为隔离源码与产物根；installed 为现有权重和 vendor 只读路径。"""
        app = root/"synlove-tts"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port = sock.getsockname()[1]
        stability = json.loads((app/"config/TtsStability.json").read_text("utf8"))
        stability["cudaLaunchBlocking"] = False
        stability["diagnosticFolder"] = str(root/"diagnostics")
        settings = root/"AcceptanceTtsStability.json"
        settings.write_text(json.dumps(stability), encoding="utf8")
        weights = installed.parents[1]/"external/models/breezeTts2-int8/Breeze-TTS-2-int8-convrot.safetensors"
        assert weights.is_file()
        os.environ["SYNLOVE_ACCEPTANCE_TTS_STREAM_KEY"] = os.urandom(24).hex()
        manager = ProcessManager(root)
        child = manager.spawn(ProcessSpec("breeze-stream",[sys.executable,"-X","utf8",
            str(app/"services/breezeTtsService.py"),"--port",str(port),"--ckpt",str(installed/"models/breezeTts2"),
            "--device","int8","--int8-ckpt",str(weights),"--int8-depth-fp32","1","--int8-gpu-gb","3.45",
            "--stability-config",str(settings),"--out-dir",str(root/"audio"),
            "--api-key-env","SYNLOVE_ACCEPTANCE_TTS_STREAM_KEY"],cwd=root,env={**os.environ,
            "PYTHONPATH":str(root),"BREEZE_REPO":str(installed/"vendor/breeze-tts"),"HF_HUB_OFFLINE":"1"}))
        base = f"http://127.0.0.1:{port}"
        health = JsonHttpClient(base,timeout=15,token=os.environ["SYNLOVE_ACCEPTANCE_TTS_STREAM_KEY"])
        try:
            end = time.monotonic()+70
            while time.monotonic() < end and child.poll() is None:
                try:
                    cold = health.request_json("GET","/health",timeout=18)
                    if cold["ok"]:
                        break
                except OSError:
                    time.sleep(.2)
            else:
                raise RuntimeError("Breeze 未启动")
            assert not cold["loaded"] and "pcm" in cold["streamingFormats"]
            diagnostic = next((root/"diagnostics").glob("*.jsonl"))
            model_pid = int(diagnostic.stem.rsplit("-",1)[1])
            proc = psutil.Process(model_pid)
            print(json.dumps({"phase":"ready","pid":model_pid,"launcherPid":child.pid,"loaded":cold["loaded"],
                              "streamingFormats":cold["streamingFormats"],"freeVramMb":cold["freeVramMb"]}),flush=True)
            client = ServiceClient({"baseURL":base+"/v1","timeoutSeconds":180,"model":"breeze-tts-2","dialect":"breeze",
                                    "apiKeyEnv":"SYNLOVE_ACCEPTANCE_TTS_STREAM_KEY"})
            options={"instruction":"清甜、自然、轻快","cfgScale":1.0,"seed":42,"maxChars":4}
            text="你好。天气好。"
            initial = self.synth(client,health,proc,"full",text,options,False)
            assert initial["chunks"]>=2 and initial["firstChunkMs"]<initial["totalMs"] and initial["nonSilent"]
            cancelled = self.synth(client,health,proc,"cancel",text,options,True)
            assert cancelled["receipt"]["cancelled"] and cancelled["receipt"]["bytes"]>0
            deadline = time.monotonic()+35
            while time.monotonic()<deadline:
                value=health.request_json("GET","/health")
                if not value["busy"]:
                    break
                time.sleep(.2)
            else:
                raise RuntimeError("流连接取消后仍未释放合成")
            released = (root/"diagnostics")
            saw_disconnect = any("synthesis_disconnected" in p.read_text("utf8",errors="replace")
                                 for p in released.rglob("*.jsonl"))
            assert saw_disconnect
            print(json.dumps({"phase":"after-cancel","busy":value["busy"],"loaded":value["loaded"],
                        "disconnectLogged":saw_disconnect}),flush=True)
            begin=time.monotonic()
            complete, fmt = client.synthesize("你好。",**options)
            with wave.open(io.BytesIO(complete)) as audio:
                pcm = audio.readframes(audio.getnframes())
                row={"phase":"wav-after-cancel","http":200,"format":fmt,"samples":audio.getnframes(),
                     "rate":audio.getframerate(),"nonSilent":any(pcm),"sha256":hashlib.sha256(complete).hexdigest(),
                     "ms":round((time.monotonic()-begin)*1000)}
            assert row["rate"]==24000 and row["nonSilent"]
            print(json.dumps(row),flush=True)
            done=health.request_json("POST","/internal/gpu/unload",{})
            assert done["ok"] and not done["loaded"]
            print(json.dumps({"phase":"unload","receipt":done}),flush=True)
        finally:
            print(json.dumps({"phase":"cleanup","stopped":manager.stop("breeze-stream",tree=True)}),flush=True)

    def synth(self, client, health, proc, phase, text, options, cancel):
        """client/health/proc 为实际模型；phase/text/options 标记调用，cancel 指示首块后断开。"""
        chunks=[]
        event=threading.Event()
        start=time.monotonic()
        usage=sum(proc.cpu_times()[:2])
        first=None

        def receive(chunk):
            """chunk 为 HTTP 解包后的 PCM，首块时记录模型仍忙的状态。"""
            nonlocal first
            if not chunks:
                first=round((time.monotonic()-start)*1000)
                print(json.dumps({"phase":phase+"-first","bytes":len(chunk),"ms":first,
                                  "busy":health.request_json("GET","/health")["busy"]}),flush=True)
            chunks.append(chunk)
            if cancel:
                event.set()

        value=client.synthesize_stream(text,on_chunk=receive,cancel_event=event,**options)
        value["firstChunk"]=value["firstChunk"].hex()[:32]
        raw=b"".join(chunks)
        result={"phase":phase,"target":"isolated real Breeze TTS","input":{"text":text,**options},
            "receipt":value,"chunks":len(chunks),"firstChunkMs":first,"totalMs":round((time.monotonic()-start)*1000),
            "nonSilent":any(raw),"pcmSha256":hashlib.sha256(raw).hexdigest(),
            "resource":{"pid":proc.pid,"cpuMs":round((sum(proc.cpu_times()[:2])-usage)*1000),
                        "rssBytes":proc.memory_info().rss}}
        assert value["format"]=="audio/pcm" and value["sampleRate"]==24000
        print(json.dumps(result,ensure_ascii=False),flush=True)
        return result


if __name__=="__main__":
    BreezeStreamAcceptance().run(*(Path(value).resolve() for value in sys.argv[1:3]))
