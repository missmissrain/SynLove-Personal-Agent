"""功能：流式 ASR 的开启边界。终端只发开启请求，本类通过 Models 确认服务并回报地址。

注册参数 root 为主项目 Path、config 为可选请求覆盖；默认从 ServiceCatalog 的 ASR 项读取。
服务未运行时请求 ModelHub 加载 asr-streaming，等待端口与模型就绪；失败抛 RuntimeError。
"""
import os
import socket
import time
from pathlib import Path

from kernel.transport.HttpJson import split_url

from services.StreamingAsrClient import StreamingAsrClient
from services.ModelHub import ModelHub
from kernel.registry.ServiceCatalog import ServiceCatalog


class AsrSession:
    """流式 ASR 的唯一开启入口。"""

    def __init__(self, root, config=None):
        """root 为主项目 Path；config 为可选请求覆盖，缺省由服务目录提供。"""
        self.root = Path(root)
        self.config = dict(config or {})

    def open(self):
        """无参数；拉起并预热 ASR，返回 {ok, ws, ready, model, loadSeconds, started}。"""
        asr = (ServiceCatalog(root=self.root,
                              voice_path=self.root / "config" / "voiceConfig.json").get_service("asr")
               if not self.config.get("asrStreamingURL") else {})
        url = self.config.get("asrStreamingURL") or asr.get("streamingURL")
        if not url:
            raise RuntimeError("流式 ASR 地址未由 ServiceCatalog 登记")
        url = os.path.expandvars(str(url))
        model = "asr-streaming"
        started = time.monotonic()
        launched = self._ensure_running(url)
        client = StreamingAsrClient(url, timeout_seconds=30)
        if not client.available():
            raise RuntimeError("流式 ASR 客户端不可用（缺少 websocket-client 或地址为空）")
        if not client.warm(timeout=120):
            raise RuntimeError("流式 ASR 未能就绪：" + url)
        return {"ok": True, "ws": url, "ready": True, "model": model,
                "launched": launched,
                "loadSeconds": round(time.monotonic() - started, 1)}

    def _ensure_running(self, url, wait_seconds=90):
        """url 为 ws 地址；端口未监听时请求 ModelHub 加载登记模型，返回是否本次请求启动。"""
        parsed = split_url(url)
        host = parsed.hostname or "127.0.0.1"
        if parsed.port is None:
            raise RuntimeError("流式 ASR 地址缺少端口")
        port = parsed.port
        was_open = self._port_open(host, port)
        registry = ServiceCatalog(root=self.root,
                                  voice_path=self.root / "config" / "voiceConfig.json")
        model = registry.get_service("asr").get("streamingURL")
        if not model or str(model).rstrip("/") != str(url).rstrip("/"):
            raise RuntimeError("流式 ASR 地址与 Models 登记不一致")
        result = ModelHub(registry=registry).manager().load("asr-streaming")
        if result.get("ok") is not True:
            raise RuntimeError("ModelHub 启动流式 ASR 失败：" + str(result.get("error") or "unknown"))
        if was_open:
            return False
        deadline = time.monotonic() + float(wait_seconds)
        while time.monotonic() < deadline:
            if self._port_open(host, port):
                return True
            time.sleep(1)
        raise RuntimeError("流式 ASR 服务在 %d 秒内未监听：%s:%d" % (wait_seconds, host, port))

    @staticmethod
    def _port_open(host, port, timeout=1.0):
        """host/port 为监听地址；返回端口是否可连接。"""
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            return False
