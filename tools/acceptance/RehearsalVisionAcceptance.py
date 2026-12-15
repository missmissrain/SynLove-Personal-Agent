"""功能：以独立的真实 Gemma 视觉模型生成预演技能草稿。参数为隔离根及已安装模型文件目录。
实现：通过回环模型 HTTP 调用，不加载插件或消息通道，只向隔离目录写草稿。
"""
import base64
import hashlib
import json
import socket
import sys
import time
from pathlib import Path

import psutil
from kernel.process.ProcessManager import ProcessManager
from kernel.process.ProcessSpec import ProcessSpec
from kernel.transport.HttpJson import JsonHttpClient, encode_json


class RehearsalVisionAcceptance:
    """真实视觉响应及资源探针，不向模型注册外部操作工具。"""

    def run(self, root, models, binary):
        """root/models/binary 分别为隔离试验根、权重目录和 llama-server。"""
        start = time.monotonic()
        source = json.loads((root / "RehearsalInput.json").read_text("utf8"))
        raw = (root / "RehearsalFixture.png").read_bytes()
        model = models / "gemma-4-E4B-it-Q4_K_M.gguf"
        projector = models / "mmproj-BF16.gguf"
        assert model.is_file() and projector.is_file() and binary.is_file()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        manager = ProcessManager(root)
        cmd = [str(binary), "--model", str(model), "--mmproj", str(projector),
               "--alias", "gemma-rehearsal", "--host", "127.0.0.1", "--port", str(port),
               "--n-gpu-layers", "0", "--no-mmproj-offload", "--threads", "6",
               "--ctx-size", "4096", "--parallel", "1", "--reasoning", "off"]
        child = manager.spawn(ProcessSpec("rehearsal-gemma", cmd, cwd=root, log_path=root / "GemmaNative.log"))
        try:
            status_api = JsonHttpClient(f"http://127.0.0.1:{port}", timeout=1)
            deadline = time.monotonic() + 100
            while child.poll() is None and time.monotonic() < deadline:
                try:
                    if status_api.request_json("GET", "/health").get("status") == "ok":
                        break
                except OSError:
                    time.sleep(.25)
            else:
                raise RuntimeError(f"Gemma 未就绪，退出码 {child.poll()}")
            print(json.dumps({"phase":"ready","pid":child.pid,"ms":round((time.monotonic()-start)*1000)}),flush=True)
            api = JsonHttpClient(f"http://127.0.0.1:{port}", timeout=175)
            proc = psutil.Process(child.pid)
            cpu_before = sum(proc.cpu_times()[:2])
            begin = time.monotonic()
            sha = hashlib.sha256(raw).hexdigest()
            request = {"model":"gemma-rehearsal","temperature":0,"max_tokens":540,"stream":False,
                       "messages":[{"role":"user","content":[
                        {"type":"image_url","image_url":{"url":"data:image/png;base64,"+base64.b64encode(raw).decode("ascii")}},
                        {"type":"text","text":source["prompt"]},
                       ]}]}
            http, body = api.request_response("POST","/v1/chat/completions",encode_json(request),accept_errors=True)
            reply = json.loads(body)
            model_reply = reply.get("choices",[{}])[0]
            content = model_reply.get("message",{}).get("content") or ""
            outcome={"phase":"vision","target":"隔离 Gemma-4-E4B 真实 GGUF + mmproj","http":http,
                     "input":{"imageSha256":sha,"expectedMarker":source["expectedMarker"],
                              "model":request["model"],"toolCount":len(request.get("tools",[]))},
                     "receipt":{"content":content,"finish":model_reply.get("finish_reason"),"usage":reply.get("usage"),
                                "error":reply.get("error"),"timings":reply.get("timings")},
                     "ms":round((time.monotonic()-begin)*1000),"resource":{"pid":child.pid,
                     "cpuMs":round((sum(proc.cpu_times()[:2])-cpu_before)*1000),
                     "rssBytes":proc.memory_info().rss,"gpuLayers":0}}
            print(json.dumps(outcome,ensure_ascii=False),flush=True)
            assert http == 200 and model_reply.get("finish_reason") == "stop"
            assert source["expectedMarker"] in content and "确认提交" in content and "等待确认" in content
            assert "停" in content and "不" in content
            draft = root / "rehearsalSkills/RehearsalFixture/SKILL.md"
            draft.parent.mkdir(parents=True, exist_ok=False)
            draft.write_text(content.strip()+"\n",encoding="utf8")
            print(json.dumps({"phase":"draft","sha256":hashlib.sha256(draft.read_bytes()).hexdigest(),
                  "bytes":draft.stat().st_size,"file":"rehearsalSkills/RehearsalFixture/SKILL.md"}),flush=True)
        finally:
            stopped = manager.stop("rehearsal-gemma",tree=True)
            print(json.dumps({"phase":"cleanup","stopped":stopped,"exitCode":child.poll()}),flush=True)
            assert stopped or child.poll() is not None


if __name__ == "__main__":
    RehearsalVisionAcceptance().run(*(Path(value).resolve() for value in sys.argv[1:4]))
